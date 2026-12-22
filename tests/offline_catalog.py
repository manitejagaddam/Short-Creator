"""Create disposable test catalogs in a clean, secret-free CI checkout."""

import json
from pathlib import Path

from core.topics import CATEGORIES
from script_creator.reserve import pack, VERSION, CATEGORIES as RESERVE
from tinygenius.devotional_series import KRISHNA


def create():
    for channel, folder in [("tiny_genius", "tinygenius"), ("zinker", "zinker")]:
        base = Path(folder) / "data"
        base.mkdir(exist_ok=True)

        def write(name, value):
            with (base / (name + ".json")).open("x", encoding="utf8") as out:
                json.dump(value, out)

        write(
            "playlists",
            {
                "playlists": [
                    dict(
                        key=key + "_v1",
                        series_key=key,
                        playlist_name=key,
                        series=key,
                        playlist_volume=1,
                        visual_mode="illustrated",
                        use_mascot=key
                        in {"science_mysteries", "space_cosmos", "magical_math"},
                        slug=key,
                        episode_ids=[],
                    )
                    for key in set(CATEGORIES[channel].values())
                ]
            },
        )
        write("long_episodes", {"episodes": []})
        scenes = [
            dict(id=i, subtitle_tenglish="Test", visual_prompt="Test", narration="Test")
            for i in range(1, 9)
        ]
        library = []
        for i, title in enumerate(
            "Amber Birch Cedar Delta Elm Fern Grove Hazel Iris Juniper".split()
        ):
            category = list(RESERVE[channel])[0]
            topic = dict(title=title, category=category, angle=title)
            story = dict(
                title=title,
                hook=title,
                scenes=scenes,
                takeaway=title,
                lesson=title,
                hook_framework="test",
                guess_prompt=title,
                cheat_sheet=[title],
                comment_cta=title,
                end_card_text=title,
            )
            meta = dict(
                date="2026-12-10",
                category=category,
                version=VERSION,
                source=None,
                score=90 + i,
                selected=True,
                facts=[title],
                manual_reserve=True,
            )
            library.append(pack(channel, topic, story, meta))
        write("reserve_library", library)
        if channel == "tiny_genius":
            chapters = [[] for _ in range(90)]
            for i, (number, *_) in enumerate(KRISHNA, 1):
                chapters[number - 1].append("@" + str(i))
            while len(chapters[0]) < 3:
                chapters[0].append("Test")
            for chapter in chapters:
                if not chapter:
                    chapter.append("Test")
            for i in range(124 - sum(map(len, chapters))):
                chapters[-i - 1].append("Test")
            write(
                "story_library",
                [
                    dict(
                        key="sb10",
                        name="Sri Krishna",
                        appearance="test",
                        first=1,
                        canto=10,
                        chapters=chapters,
                    ),
                    dict(
                        key="test",
                        name="Dhruva",
                        appearance="test",
                        first=1,
                        canto=4,
                        chapters=[["Test"]],
                    ),
                ],
            )
            write(
                "series_scripts",
                {
                    str(i): dict(title="Test " + str(i), script_override=scenes)
                    for i in range(1, 15)
                },
            )


if __name__ == "__main__":
    create()
