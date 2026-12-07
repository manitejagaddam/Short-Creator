"""End-to-end build script for demo_short.mp4."""

from __future__ import annotations

import generate_audio
import generate_scenes
import render_video


def main() -> None:
    print("[1/3] Generating TTS voiceover, music & SFX...")
    generate_audio.main()
    print("[2/3] Generating 9:16 storybook scene illustrations...")
    generate_scenes.render_all_scenes()
    print("[3/3] Rendering final demo_short.mp4...")
    render_video.render_video()


if __name__ == "__main__":
    main()
