"""Isolated per-channel YouTube, Cloudinary, Instagram, and Facebook uploaders.

Wraps `core.shared.youtube_core` and `core.shared.cloudinary_client` using explicit
`ChannelConfig` credentials and `ChannelLockValidator` N-way isolation checks.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from core.shared.stage_timing import timed
from core.auth import ChannelLockValidator
from core.config import REPO_ROOT, ChannelConfig
from core.shared.quota_ledger import COST_TABLE
from core.shared.cloudinary_client import (
    check_ig_publishing_limit,
    delete_from_cloudinary,
    fetch_fb_page_insights,
    fetch_fb_tagged,
    fetch_ig_conversations,
    fetch_ig_tags,
    parse_cloudinary_url,
    post_fb_video_comment,
    post_ig_media_comment,
    publish_ig_carousel,
    publish_ig_story,
    upload_facebook_reel,
    upload_instagram_reel,
    upload_to_cloudinary,
)
from core.shared.youtube_core import (
    YOUTUBE_SCOPES,
    add_video_to_playlist,
    authenticate_oauth,
    create_playlist,
    extract_video_id,
    list_channel_comment_threads,
    list_my_playlists,
    list_playlist_videos,
    list_recent_uploads,
    load_client_config,
    post_top_comment,
    refresh_access_token,
    reply_to_yt_comment,
    token_has_analytics_scope,
    update_video_metadata,
    upload_long_video as _yt_upload_long_video,
    upload_short_video,
    upload_video_caption,
)


class YouTubeChannelUploader:
    """Credential-isolated YouTube Shorts & playlist uploader for one `ChannelConfig`."""

    def __init__(
        self,
        cfg: ChannelConfig,
        lock: ChannelLockValidator | None = None,
        *,
        repo_root: Path = REPO_ROOT,
    ) -> None:
        self.cfg = cfg
        self.repo_root = Path(repo_root)
        self.lock = lock or ChannelLockValidator(cfg, [cfg], repo_root=self.repo_root)

    def check_youtube_config(self, verify_live: bool = False) -> dict[str, Any]:
        """Validate YouTube OAuth files and N-way channel lock."""
        rep = self.lock.verify_youtube_lock(verify_live=verify_live)
        if "has_analytics_scope" not in rep:
            rep["has_analytics_scope"] = token_has_analytics_scope(
                self.cfg.resolve_youtube_token_path(self.repo_root)
            )
        return rep

    def authenticate(self, open_browser: bool = True) -> Path:
        """Run loopback OAuth flow saving credentials strictly to this channel's token path."""
        secrets_path = self.cfg.resolve_youtube_secrets_path(self.repo_root)
        token_path = self.cfg.resolve_youtube_token_path(self.repo_root)
        return authenticate_oauth(
            secrets_path,
            token_path,
            scopes=YOUTUBE_SCOPES,
            open_browser=open_browser,
            prompt="consent select_account" if self.cfg.env_prefix else "consent",
            success_message=f"{self.cfg.display_name} YouTube authorization complete! You may close this window.",
            pre_auth_notice=(
                f"IMPORTANT: Select ONLY the '{self.cfg.display_name}' YouTube channel during OAuth consent."
            ),
        )

    def _assert_lock_and_token(
        self,
        *,
        verify_live: bool = True,
        require_playlist_scope: bool = False,
    ) -> str:
        rep = self.lock.verify_youtube_lock(verify_live=verify_live)
        if rep["collision_blocked"] or not rep["ready_to_upload"]:
            raise RuntimeError(
                f"YouTube operation blocked for '{self.cfg.slug}': "
                + ("; ".join(rep["errors"]) or "channel unverified")
            )
        if require_playlist_scope and not rep.get("has_playlist_scope"):
            raise RuntimeError(
                f"YouTube token for '{self.cfg.slug}' lacks youtube.force-ssl playlist scope."
            )
        secrets_path = self.cfg.resolve_youtube_secrets_path(self.repo_root)
        token_path = self.cfg.resolve_youtube_token_path(self.repo_root)
        _, client_cfg = load_client_config(secrets_path)
        return refresh_access_token(
            client_cfg,
            token_path,
            record_refreshed_at=not bool(self.cfg.env_prefix),
            missing_refresh_msg=(
                f"No refresh_token found in {token_path.name}; re-run --auth for '{self.cfg.slug}'."
            ),
        )

    def _resolve_upload_options(
        self,
        *,
        is_short: bool,
        privacy_status: str | None,
        made_for_kids: bool | None,
        category_id: str | None,
        default_tags: list[str] | None,
        hashtag_suffix: str | None,
    ) -> tuple[str, bool, str, list[str], str]:
        resolved_privacy = (
            privacy_status
            or self.cfg.setting("YOUTUBE_DEFAULT_PRIVACY", self.cfg.default_privacy)
            or self.cfg.default_privacy
            or "public"
        ).strip()
        resolved_kids = self.cfg.made_for_kids if made_for_kids is None else bool(made_for_kids)
        resolved_cat = str(category_id or self.cfg.youtube_category_id or "27")
        if default_tags is not None:
            resolved_default_tags = list(default_tags)
        else:
            fallback = [self.cfg.display_name, "Shorts"] if is_short else [self.cfg.display_name]
            raw_defaults = list(self.cfg.extra.get("default_tags") or fallback)
            resolved_default_tags = (
                raw_defaults
                if is_short
                else [t for t in raw_defaults if str(t).strip().lower() != "shorts"]
            )
        if hashtag_suffix is not None:
            resolved_suffix = str(hashtag_suffix)
        elif is_short:
            resolved_suffix = str(self.cfg.extra.get("hashtag_suffix") or "#Shorts")
        else:
            resolved_suffix = ""
        return resolved_privacy, resolved_kids, resolved_cat, resolved_default_tags, resolved_suffix

    def _maybe_post_starter_comment(
        self,
        res: dict[str, str],
        *,
        access_token: str,
        resolved_kids: bool,
        auto_comment: bool,
        comment_text: str | None,
        logger: Any,
    ) -> None:
        if auto_comment and not resolved_kids and (comment_text or "").strip():
            token_path = self.cfg.resolve_youtube_token_path(self.repo_root)
            comment_res = post_top_comment(
                res["video_id"],
                str(comment_text).strip(),
                access_token,
                token_path=token_path,
                logger=logger,
            )
            if comment_res:
                res["comment_id"] = comment_res.get("comment_id", "")
                res["comment_url"] = comment_res.get("comment_url", "")

    @timed("youtube")
    def upload_short(
        self,
        video_path: Path | str,
        title: str,
        description: str,
        *,
        tags: list[str] | None = None,
        privacy_status: str | None = None,
        thumbnail_path: Path | str | None = None,
        publish_at: str | None = None,
        made_for_kids: bool | None = None,
        comment_text: str | None = None,
        auto_comment: bool = True,
        default_tags: list[str] | None = None,
        category_id: str | None = None,
        hashtag_suffix: str | None = None,
        default_language: str | None = None,
        default_audio_language: str | None = None,
        is_short: bool = True,
        verify_live_lock: bool = True,
        logger: Any = None,
    ) -> dict[str, str]:
        """Verify channel lock and upload a vertical MP4 Short (or long video if `is_short=False`) + optional comment."""
        vpath = Path(video_path)
        if not vpath.exists():
            raise FileNotFoundError(f"Video file not found: {vpath}")

        access_token = self._assert_lock_and_token(verify_live=verify_live_lock)
        resolved_privacy, resolved_kids, resolved_cat, resolved_default_tags, resolved_suffix = (
            self._resolve_upload_options(
                is_short=is_short,
                privacy_status=privacy_status,
                made_for_kids=made_for_kids,
                category_id=category_id,
                default_tags=default_tags,
                hashtag_suffix=hashtag_suffix,
            )
        )

        resolved_lang = (
            default_language
            if default_language is not None
            else str(self.cfg.extra.get("youtube_default_language") or "").strip() or None
        )
        resolved_audio_lang = (
            default_audio_language
            if default_audio_language is not None
            else str(self.cfg.extra.get("youtube_default_audio_language") or "").strip() or None
        )
        res = upload_short_video(
            video_path=vpath,
            access_token=access_token,
            title=title,
            description=description,
            tags=tags,
            default_tags=resolved_default_tags,
            category_id=resolved_cat,
            privacy_status=resolved_privacy,
            publish_at=publish_at,
            made_for_kids=resolved_kids,
            thumbnail_path=thumbnail_path,
            hashtag_suffix=resolved_suffix,
            default_language=resolved_lang,
            default_audio_language=resolved_audio_lang,
            is_short=is_short,
            logger=logger,
        )
        self._maybe_post_starter_comment(
            res,
            access_token=access_token,
            resolved_kids=resolved_kids,
            auto_comment=auto_comment,
            comment_text=comment_text,
            logger=logger,
        )
        return res

    def upload_long_video(
        self,
        video_path: Path | str,
        title: str,
        description: str,
        *,
        tags: list[str] | None = None,
        privacy_status: str | None = None,
        thumbnail_path: Path | str | None = None,
        publish_at: str | None = None,
        made_for_kids: bool | None = None,
        comment_text: str | None = None,
        auto_comment: bool = True,
        default_tags: list[str] | None = None,
        category_id: str | None = None,
        hashtag_suffix: str = "",
        captions_srt_path: Path | str | None = None,
        captions_language: str = "en",
        captions_name: str = "English",
        default_language: str | None = None,
        default_audio_language: str | None = None,
        verify_live_lock: bool = True,
        logger: Any = None,
    ) -> dict[str, str]:
        """Verify channel lock and upload a long-form YouTube video (`watch?v=`, no `#Shorts`, optional `.srt`)."""
        vpath = Path(video_path)
        if not vpath.exists():
            raise FileNotFoundError(f"Video file not found: {vpath}")

        access_token = self._assert_lock_and_token(verify_live=verify_live_lock)
        resolved_privacy, resolved_kids, resolved_cat, resolved_default_tags, resolved_suffix = (
            self._resolve_upload_options(
                is_short=False,
                privacy_status=privacy_status,
                made_for_kids=made_for_kids,
                category_id=category_id,
                default_tags=default_tags,
                hashtag_suffix=hashtag_suffix,
            )
        )

        resolved_lang = (
            default_language
            if default_language is not None
            else str(self.cfg.extra.get("youtube_default_language") or "").strip() or None
        )
        resolved_audio_lang = (
            default_audio_language
            if default_audio_language is not None
            else str(self.cfg.extra.get("youtube_default_audio_language") or "").strip() or None
        )
        res = _yt_upload_long_video(
            video_path=vpath,
            access_token=access_token,
            title=title,
            description=description,
            tags=tags,
            default_tags=resolved_default_tags,
            category_id=resolved_cat,
            privacy_status=resolved_privacy,
            publish_at=publish_at,
            made_for_kids=resolved_kids,
            thumbnail_path=thumbnail_path,
            hashtag_suffix=resolved_suffix,
            captions_srt_path=captions_srt_path,
            captions_language=captions_language,
            captions_name=captions_name,
            default_language=resolved_lang,
            default_audio_language=resolved_audio_lang,
            logger=logger,
        )
        self._maybe_post_starter_comment(
            res,
            access_token=access_token,
            resolved_kids=resolved_kids,
            auto_comment=auto_comment,
            comment_text=comment_text,
            logger=logger,
        )
        return res

    def find_recent_upload_by_title(
        self,
        title: str,
        *,
        max_age_hours: float = 72.0,
        exclude_video_ids: set[str] | frozenset[str] | None = None,
        max_results: int = 25,
    ) -> dict[str, str] | None:
        """Duplicate-upload guard: look for a just-uploaded video with the same title (1 quota unit).

        Reads the channel's uploads playlist. Returns the matching `{video_id, title, published_at}`
        or None. Raises on API/auth errors; callers must treat any failure as "not found".
        """
        channel_id = self.cfg.resolved_youtube_channel_id
        if not channel_id:
            return None
        wanted = " ".join(str(title or "").split()).casefold()
        if not wanted:
            return None
        access_token = self._assert_lock_and_token(verify_live=False)
        excluded = set(exclude_video_ids or ())
        cutoff = None
        if max_age_hours and max_age_hours > 0:
            import datetime as _dt

            cutoff = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=float(max_age_hours))
        from core.shared.util import parse_iso_dt

        matches = []
        for item in list_recent_uploads(access_token, channel_id, max_results=max_results):
            if item["video_id"] in excluded:
                continue
            if " ".join(item["title"].split()).casefold() != wanted:
                continue
            published = parse_iso_dt(item.get("published_at"))
            if cutoff is not None and published is not None and published < cutoff:
                continue
            matches.append(item)
        return matches[0] if len(matches) == 1 else None

    def ensure_playlist_and_add(
        self,
        ep: dict[str, Any],
        video_id: str | None = None,
        *,
        playlist_name: str | None = None,
        playlist_description: str = "",
        privacy: str | None = None,
        position: int | None = None,
        existing_playlists: dict[str, str] | None = None,
        on_quota: Callable[[int, str], Any] | None = None,
    ) -> str | None:
        """Ensure target YouTube playlist exists and insert the episode's video ID."""
        access_token = self._assert_lock_and_token(
            verify_live=True, require_playlist_scope=True
        )
        vid = (video_id or extract_video_id(ep.get("youtube_url")) or "").strip()
        pname = str(
            playlist_name
            or ep.get("playlist_name")
            or ep.get("series")
            or self.cfg.display_name
        ).strip()
        pl_id = str(ep.get("youtube_playlist_id") or "").strip()
        used_cached_pl_id = bool(pl_id)

        def _charge(units: int, label: str) -> None:
            if on_quota is not None and units > 0:
                on_quota(units, label)

        def _is_playlist_not_found(exc: Exception) -> bool:
            return bool(re.search(r"failed \(404\)|playlistNotFound", str(exc), re.IGNORECASE))

        def _resolve_or_create_playlist(
            *,
            skip_id: str = "",
            ignore_existing_cache: bool = False,
        ) -> tuple[str, bool]:
            if existing_playlists is not None and not ignore_existing_cache:
                known = existing_playlists
            else:
                try:
                    known = list_my_playlists(access_token)
                finally:
                    _charge(COST_TABLE["list"], "list")
            candidate = str(known.get(pname) or "").strip()
            if candidate and candidate != skip_id:
                return candidate, False
            try:
                created_id = create_playlist(
                    access_token,
                    pname,
                    playlist_description,
                    privacy=privacy or self.cfg.default_privacy or "public",
                )
            finally:
                _charge(COST_TABLE["playlist_create"], "playlist_create")
            return created_id, True

        freshly_created = False
        if not pl_id:
            pl_id, freshly_created = _resolve_or_create_playlist()
        ep["youtube_playlist_id"] = pl_id

        if vid:
            items: dict[str, Any] = {}
            if not freshly_created:
                try:
                    try:
                        items = list_playlist_videos(access_token, pl_id)
                    finally:
                        _charge(COST_TABLE["list"], "list")
                except RuntimeError as exc:
                    if not (used_cached_pl_id and _is_playlist_not_found(exc)):
                        raise
                    stale_id = pl_id
                    ep.pop("youtube_playlist_id", None)
                    pl_id, freshly_created = _resolve_or_create_playlist(
                        skip_id=stale_id,
                        ignore_existing_cache=True,
                    )
                    ep["youtube_playlist_id"] = pl_id
                    if not freshly_created:
                        try:
                            items = list_playlist_videos(access_token, pl_id)
                        finally:
                            _charge(COST_TABLE["list"], "list")
            if vid not in items:
                if freshly_created:
                    import time as _time

                    _time.sleep(2.5)
                raw_pos = position if position is not None else (int(ep.get("playlist_order") or 1) - 1)
                pos = min(len(items), max(0, int(raw_pos)))
                try:
                    add_video_to_playlist(access_token, pl_id, vid, position=pos)
                finally:
                    _charge(COST_TABLE["playlist_insert"], "playlist_insert")
        return pl_id

    def sync_playlists(
        self,
        episodes: list[dict[str, Any]],
        playlists_catalog: list[dict[str, Any]] | dict[str, Any] | None = None,
        *,
        logger: Any = None,
    ) -> dict[str, Any]:
        """Create missing channel playlists on YouTube and add uploaded episode videos in order."""
        access_token = self._assert_lock_and_token(
            verify_live=True, require_playlist_scope=True
        )

        if playlists_catalog is None:
            pfile = self.cfg.paths.playlists_file
            if pfile.is_file():
                playlists_catalog = json.loads(pfile.read_text(encoding="utf-8"))
            else:
                playlists_catalog = []

        if isinstance(playlists_catalog, dict):
            entries = list(playlists_catalog.get("playlists") or [])
        else:
            entries = list(playlists_catalog)

        existing = list_my_playlists(access_token)
        ep_by_id = {
            int(ep["episode_id"]): ep
            for ep in episodes
            if isinstance(ep, dict) and ep.get("episode_id") is not None
        }

        created_count = 0
        added_videos = 0

        for pl in entries:
            if not isinstance(pl, dict):
                continue
            pname = str(pl.get("playlist_name") or pl.get("title") or "").strip()
            if not pname:
                continue
            pl_id = str(pl.get("youtube_playlist_id") or existing.get(pname) or "").strip()
            freshly_created = False
            if not pl_id:
                pl_id = create_playlist(
                    access_token,
                    pname,
                    str(pl.get("description") or ""),
                    privacy=str(pl.get("privacy") or self.cfg.default_privacy or "public"),
                )
                freshly_created = True
                created_count += 1
                existing[pname] = pl_id
                if logger is not None:
                    logger.info("Created YouTube playlist '%s' (%s)", pname, pl_id)

            pl["youtube_playlist_id"] = pl_id
            pl["youtube_playlist_url"] = f"https://www.youtube.com/playlist?list={pl_id}"

            if freshly_created:
                existing_items = {}
            else:
                existing_items = list_playlist_videos(access_token, pl_id)
            ep_ids = pl.get("episode_ids")
            if isinstance(ep_ids, list) and ep_ids:
                target_eps = [ep_by_id[int(eid)] for eid in ep_ids if int(eid) in ep_by_id]
            else:
                pl_key = str(pl.get("key") or pl.get("playlist_key") or "").strip()
                target_eps = [
                    ep
                    for ep in episodes
                    if isinstance(ep, dict)
                    and (not pl_key or str(ep.get("playlist_key") or "").strip() == pl_key)
                ]

            for ep in target_eps:
                if ep.get("dedicated_playlist") and ep["dedicated_playlist"] != pname:
                    continue
                ep["youtube_playlist_id"] = pl_id
                vid = extract_video_id(ep.get("youtube_url"))
                if vid and vid not in existing_items:
                    pos = min(
                        len(existing_items),
                        max(0, int(ep.get("playlist_order") or 1) - 1),
                    )
                    add_video_to_playlist(access_token, pl_id, vid, position=pos)
                    existing_items[vid] = {"position": pos}
                    added_videos += 1
                    if logger is not None:
                        logger.info(
                            "Added Ep %s (%s) to playlist '%s' at pos %s",
                            ep.get("episode_id"),
                            vid,
                            pname,
                            pos,
                        )

        return {
            "channel": self.cfg.slug,
            "created": created_count,
            "added_videos": added_videos,
            "playlists": entries,
        }

    def upload_caption(
        self,
        video_id: str,
        caption_path: Path | str,
        *,
        language: str = "en",
        name: str = "English",
        logger: Any = None,
    ) -> dict[str, str] | None:
        """Upload a .srt/.vtt caption track to a published YouTube Short (`youtube.force-ssl`)."""
        cpath = Path(caption_path)
        if not video_id or not cpath.is_file():
            return None
        access_token = self._assert_lock_and_token(verify_live=False, require_playlist_scope=True)
        return upload_video_caption(
            access_token,
            video_id,
            cpath,
            language=language,
            name=name,
            logger=logger,
        )

    def update_video_metadata(
        self,
        video_id: str,
        *,
        title: str | None = None,
        description: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Refresh snippet title/description/tags on an existing YouTube video."""
        access_token = self._assert_lock_and_token(verify_live=True, require_playlist_scope=True)
        return update_video_metadata(
            access_token,
            video_id,
            title=title,
            description=description,
            tags=tags,
            category_id=str(self.cfg.youtube_category_id or "27"),
        )

    def reply_to_comment(self, parent_comment_id: str, text: str) -> dict[str, str] | None:
        """Reply to a YouTube comment (`youtube.force-ssl`)."""
        access_token = self._assert_lock_and_token(verify_live=False, require_playlist_scope=True)
        return reply_to_yt_comment(access_token, parent_comment_id, text)

    def list_channel_comments(self, *, max_results: int = 25) -> list[dict[str, Any]]:
        """List recent channel-wide YouTube comment threads."""
        rep = self.lock.verify_youtube_lock(verify_live=True)
        cid = str(
            rep.get("actual_channel_id")
            or rep.get("expected_channel_id")
            or rep.get("channel_id")
            or ""
        ).strip()
        if not cid or rep.get("collision_blocked"):
            return []
        access_token = self._assert_lock_and_token(verify_live=False)
        return list_channel_comment_threads(access_token, cid, max_results=max_results)


class MetaChannelUploader:
    """Credential-isolated Cloudinary, Instagram Reels, and Facebook Reels uploader."""

    def __init__(
        self,
        cfg: ChannelConfig,
        lock: ChannelLockValidator | None = None,
        *,
        repo_root: Path = REPO_ROOT,
    ) -> None:
        self.cfg = cfg
        self.repo_root = Path(repo_root)
        self.lock = lock or ChannelLockValidator(cfg, [cfg], repo_root=self.repo_root)

    def check_instagram_config(self, verify_live: bool = False) -> dict[str, Any]:
        """Validate isolated Instagram Graph API & media hosting config."""
        rep = self.lock.verify_meta_lock(verify_live=verify_live)
        return {
            "channel": self.cfg.slug,
            "has_ig_user_id": rep["has_ig_user_id"],
            "has_meta_access_token": rep["has_meta_access_token"],
            "hosting_mode": rep["hosting_mode"],
            "has_cloudinary": rep["has_cloudinary"],
            "has_public_media_base_url": rep["has_public_media_base_url"],
            "ig_username": rep["ig_username"],
            "collision_blocked": rep["collision_blocked"],
            "ready_to_upload": rep["ig_ready"],
            "errors": rep["ig_errors"],
        }

    def check_facebook_config(self, verify_live: bool = True) -> dict[str, Any]:
        """Validate isolated Facebook Page ID, token, and permissions."""
        rep = self.lock.verify_meta_lock(verify_live=verify_live)
        return {
            "channel": self.cfg.slug,
            "has_fb_page_id": rep["has_fb_page_id"],
            "fb_page_id": rep["fb_page_id"],
            "has_meta_access_token": rep["has_meta_access_token"],
            "page_name": rep["fb_page_name"],
            "has_page_access_token": rep["has_page_access_token"],
            "has_pages_manage_posts": rep["has_pages_manage_posts"],
            "collision_blocked": rep["collision_blocked"],
            "ready_to_upload": rep["fb_ready"],
            "errors": rep["fb_errors"],
        }

    def _cloudinary_public_id(self, ep: dict[str, Any], vpath: Path) -> str:
        ep_id = int(ep.get("episode_id", 0) or 0)
        chapter = (ep.get("topic_reference") or {}).get("chapter")
        if self.cfg.slug == "tiny_genius" and chapter and ep_id > 0:
            return f"tiny_genius/series/chapter_{int(chapter['index']):04d}/ep_{ep_id}"
        if ep_id > 0:
            fmt = f"ep_{ep_id:02d}" if self.cfg.slug != "tiny_genius" else f"ep_{ep_id}"
            return f"{self.cfg.slug}/episodes/{fmt}"
        return f"{self.cfg.slug}/episodes/{vpath.stem}"

    @timed("cloudinary")
    def upload_cloudinary_cache(
        self,
        ep: dict[str, Any],
        video_path: Path | str,
        *,
        overwrite: bool = True,
    ) -> str | None:
        """Upload episode MP4 to this channel's Cloudinary cache and store `cloudinary_public_id`."""
        cloudinary_raw = self.cfg.setting("CLOUDINARY_URL", "")
        vpath = Path(video_path)
        if not cloudinary_raw or not vpath.is_file():
            return None
        cld_cfg = parse_cloudinary_url(
            cloudinary_raw, var_name=f"{self.cfg.env_prefix}CLOUDINARY_URL"
        )
        public_id = self._cloudinary_public_id(ep, vpath)
        secure_url, returned_id = upload_to_cloudinary(
            vpath,
            cld_cfg,
            resource_type="video",
            public_id=public_id,
            overwrite=overwrite,
            invalidate=overwrite,
            default_prefix=f"{self.cfg.slug}_tmp",
        )
        ep["cloudinary_public_id"] = returned_id
        return secure_url

    def delete_cloudinary_cache(self, ep: dict[str, Any]) -> bool:
        """Destroy cached Cloudinary MP4 only after enabled platforms finish."""
        cloudinary_raw = self.cfg.setting("CLOUDINARY_URL", "")
        ep_id = int(ep.get("episode_id", 0) or 0)
        public_id = str(ep.get("cloudinary_public_id") or "").strip()
        if (
            not public_id
            and "res.cloudinary.com" in str(ep.get("storage_video_url") or "")
            and ep_id > 0
        ):
            fmt = f"ep_{ep_id:02d}" if self.cfg.slug != "tiny_genius" else f"ep_{ep_id}"
            public_id = f"{self.cfg.slug}/episodes/{fmt}"
        if not cloudinary_raw or not public_id:
            return False
        cld_cfg = parse_cloudinary_url(
            cloudinary_raw, var_name=f"{self.cfg.env_prefix}CLOUDINARY_URL"
        )
        deleted = delete_from_cloudinary(public_id, cld_cfg, resource_type="video")
        if deleted:
            ep.pop("cloudinary_public_id", None)
            if "res.cloudinary.com" in str(ep.get("storage_video_url") or ""):
                ep.pop("storage_video_url", None)
        return deleted

    @timed("instagram")
    def upload_ig_reel(
        self,
        video_path: Path | str | None,
        caption: str,
        *,
        cover_path: Path | str | None = None,
        share_to_feed: bool = True,
        poll_interval: float = 5.0,
        poll_timeout: float = 180.0,
        video_url: str | None = None,
    ) -> dict[str, str]:
        """Upload a vertical video as an Instagram Reel using isolated channel credentials."""
        preset_url = str(video_url or "").strip()
        vpath = Path(video_path) if video_path else None
        if not preset_url and (vpath is None or not vpath.exists()):
            raise FileNotFoundError(f"Video file not found: {video_path}")

        ig_rep = self.check_instagram_config(verify_live=False)
        has_preset_url = preset_url.startswith(("http://", "https://"))
        if (
            ig_rep["collision_blocked"]
            or not ig_rep["has_ig_user_id"]
            or not ig_rep["has_meta_access_token"]
            or (not ig_rep["ready_to_upload"] and not has_preset_url)
        ):
            raise RuntimeError(
                f"Instagram upload blocked/not ready for '{self.cfg.slug}': "
                + "; ".join(ig_rep["errors"])
            )

        return upload_instagram_reel(
            ig_user_id=self.cfg.setting("IG_USER_ID", ""),
            access_token=self.cfg.setting("META_ACCESS_TOKEN", ""),
            video_path=video_path,
            caption=caption,
            cover_path=cover_path,
            share_to_feed=share_to_feed,
            poll_interval=poll_interval,
            poll_timeout=poll_timeout,
            video_url=video_url,
            cloudinary_url=self.cfg.setting("CLOUDINARY_URL", ""),
            public_media_base_url=self.cfg.setting("PUBLIC_MEDIA_BASE_URL", ""),
            tmp_prefix=f"{self.cfg.slug}_tmp",
            cloudinary_var_name=f"{self.cfg.env_prefix}CLOUDINARY_URL",
        )

    @timed("facebook")
    def upload_fb_reel(
        self,
        video_path: Path | str,
        description: str,
        *,
        title: str | None = None,
        scheduled_publish_time: int | None = None,
    ) -> dict[str, str]:
        """Upload a vertical video as a Facebook Page Reel using isolated channel credentials."""
        vpath = Path(video_path)
        if not vpath.exists():
            raise FileNotFoundError(f"Video file not found: {vpath}")

        fb_rep = self.check_facebook_config(verify_live=True)
        if fb_rep["collision_blocked"] or not fb_rep["ready_to_upload"]:
            raise RuntimeError(
                f"Facebook upload blocked/not ready for '{self.cfg.slug}': "
                + "; ".join(fb_rep["errors"])
            )

        return upload_facebook_reel(
            fb_page_id=self.cfg.setting("FB_PAGE_ID", ""),
            access_token=self.cfg.setting("META_ACCESS_TOKEN", ""),
            video_path=vpath,
            description=description,
            title=title,
            scheduled_publish_time=scheduled_publish_time,
        )

    def check_ig_publishing_limit(self) -> dict[str, Any]:
        """Inspect current 24h Instagram content publishing quota."""
        return check_ig_publishing_limit(
            self.cfg.setting("IG_USER_ID", ""),
            self.cfg.setting("META_ACCESS_TOKEN", ""),
        )

    def post_ig_comment(self, media_id: str, message: str) -> dict[str, Any]:
        """Post a starter/reply comment on an IG media item if `instagram_manage_comments` is granted."""
        return post_ig_media_comment(
            media_id,
            self.cfg.setting("META_ACCESS_TOKEN", ""),
            message,
        )

    def post_fb_comment(self, video_id: str, message: str) -> dict[str, Any]:
        """Post a starter/reply comment on an FB Reel/video if `pages_manage_engagement` is granted."""
        return post_fb_video_comment(
            self.cfg.setting("FB_PAGE_ID", ""),
            self.cfg.setting("META_ACCESS_TOKEN", ""),
            video_id,
            message,
        )

    def fetch_fb_page_insights(self, period: str = "days_28") -> dict[str, Any]:
        """Fetch non-deprecated FB Page insights via Page token."""
        return fetch_fb_page_insights(
            self.cfg.setting("FB_PAGE_ID", ""),
            self.cfg.setting("META_ACCESS_TOKEN", ""),
            period=period,
        )

    def fetch_tags(self, limit: int = 20) -> dict[str, Any]:
        """Poll IG `/tags` and FB `/tagged` feeds for this channel cleanly."""
        ig_id = self.cfg.setting("IG_USER_ID", "")
        fb_id = self.cfg.setting("FB_PAGE_ID", "")
        token = self.cfg.setting("META_ACCESS_TOKEN", "")
        return {
            "instagram": fetch_ig_tags(ig_id, token, limit=limit),
            "facebook": fetch_fb_tagged(fb_id, token, limit=limit),
        }

    def fetch_ig_conversations(self, limit: int = 20) -> dict[str, Any]:
        """Fetch recent IG Direct conversations (`instagram_manage_messages`)."""
        return fetch_ig_conversations(
            self.cfg.setting("IG_USER_ID", ""),
            self.cfg.setting("META_ACCESS_TOKEN", ""),
            limit=limit,
        )

    def publish_ig_story(self, media_path: Path | str, *, is_video: bool = False) -> dict[str, str]:
        """Publish an Instagram Story teaser for this channel."""
        rep = self.check_instagram_config(verify_live=False)
        if rep["collision_blocked"] or not rep["ready_to_upload"]:
            raise RuntimeError(f"IG Story blocked/not ready for '{self.cfg.slug}': {'; '.join(rep['errors'])}")
        return publish_ig_story(
            ig_user_id=self.cfg.setting("IG_USER_ID", ""),
            access_token=self.cfg.setting("META_ACCESS_TOKEN", ""),
            media_path=media_path,
            is_video=is_video,
            cloudinary_url=self.cfg.setting("CLOUDINARY_URL", ""),
            tmp_prefix=f"{self.cfg.slug}_story_tmp",
            cloudinary_var_name=f"{self.cfg.env_prefix}CLOUDINARY_URL",
        )

    def publish_ig_carousel(self, image_paths: list[Path | str], caption: str) -> dict[str, str]:
        """Publish an Instagram Carousel summary post for this channel."""
        rep = self.check_instagram_config(verify_live=False)
        if rep["collision_blocked"] or not rep["ready_to_upload"]:
            raise RuntimeError(f"IG Carousel blocked/not ready for '{self.cfg.slug}': {'; '.join(rep['errors'])}")
        return publish_ig_carousel(
            ig_user_id=self.cfg.setting("IG_USER_ID", ""),
            access_token=self.cfg.setting("META_ACCESS_TOKEN", ""),
            image_paths=image_paths,
            caption=caption,
            cloudinary_url=self.cfg.setting("CLOUDINARY_URL", ""),
            tmp_prefix=f"{self.cfg.slug}_carousel_tmp",
            cloudinary_var_name=f"{self.cfg.env_prefix}CLOUDINARY_URL",
        )


__all__ = [
    "MetaChannelUploader",
    "YouTubeChannelUploader",
]
