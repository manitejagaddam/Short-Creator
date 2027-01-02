# ---------------------------------------------------------------------------
# Zinker Shorts · English comedy helper (kept for shared imports like long_episode_store)
# ---------------------------------------------------------------------------

COMEDY = """Write an original Zinker Short. Use the topic as a seed for a fresh incident. Keep one setting, one small problem and the same people throughout. Make it clear what the student wants and why a reasonable person would try the first fix. Use a specific local detail only where it belongs.

BUILD THE COMEDY
Silently choose the payoff first. Check which object must be visible at the start for the ending to feel fair. Keep that object in its proper place through the story. Avoid a last-second stranger, coincidence or new gadget.
1-2 Show the odd choice and its honest purpose. Establish the clue without announcing that it matters.
3-4 Let the first fix almost work. A small physical consequence makes the next move necessary.
5-6 Give the student a clever adjustment and a brief moment of apparent success. Change the situation in each scene.
7 Show the last piece of evidence. Leave the meaning open.
8 Return to the opening detail with a gentle surprise in one complete sentence.
Vary the rhythm. Use 80-115 spoken words total, aiming for 90-104. Count only narration. Prefer one complete sentence per scene. A listener with eyes closed should understand why each choice follows."""

ZINKER_OUTPUT_AND_CAST = """OUTPUT
Use only title, scenes, comment_cta and end_card_text at the top level. Keep the title short and specific without giving away the turn. Write one relevant audience question for comment_cta and a short callback for end_card_text. Neither is spoken.
Each scene has exactly these fields (each scene captures one visible instant for the illustrator; omit image_prompt — a dedicated illustrator writes all eight next):
narration — complete spoken English, no visual production cues.
delivery — give the same bedtime narrator a subtle cue, such as quietly curious, gently amused or soft and unhurried.
on_screen_text — 1-3 words, at most 18 characters, for the editor. Never spoil the reveal.
music_mood — short mood phrase.
duration_hint — JSON number from 3 to 8 seconds, matched to line length.
pause_after_sec — JSON number from 0.30 to 0.55. Allow a little extra space before the payoff.
Use Narrator and STORY on every beat as the fixed voice and badge. The application sets them. Do not add speaker or badge keys. Keep visual identifiers (orange scarf, round glasses, green paper crown) out of narration.
If voice_example_do_not_copy_plot is provided, study its warmth, cadence, and sentence endings ONLY — never reuse its objects, characters, setting, or plot."""

ZINKER_CAST_RULE = (
    "CAST\n"
    "Use watercolor stickmen only. For each visible lead use the exact phrase orange scarf, "
    "for the calm friend round glasses, for the lively friend green paper crown. "
    "Keep these features with their owners. Mention only those in frame. Show the joke through eye direction, the changing prop and a readable silhouette. "
    "Start every prop-only image_prompt with the exact words Still life."
)

ZINKER_SELF_CHECK = (
    "Before returning JSON, listen to the last few words of each line. Rewrite any sudden stop or repeated ending. "
    "Check that removing all overlays still leaves a complete, funny story. Verify eight distinct beats, exact keys, "
    "word and character limits, numeric timing and one final reveal."
)

VOICE_EXAMPLE_ZINKER = [
    {"narration": "Do you know why one little boy wrapped his tiffin in a towel?", "delivery": "softly curious", "on_screen_text": "Silent reading", "music_mood": "light pizzicato", "duration_hint": 6.2, "pause_after_sec": 0.35},
    {"narration": "He wanted a quiet snack, and even a tiny clink could reach the last bench.", "delivery": "sharing a secret", "on_screen_text": "One tiny clink", "music_mood": "soft suspense", "duration_hint": 7.0, "pause_after_sec": 0.34},
    {"narration": "So he eased the lid along, just a little at a time.", "delivery": "slow and careful", "on_screen_text": "Easy does it", "music_mood": "gentle plucks", "duration_hint": 5.6, "pause_after_sec": 0.38},
    {"narration": "All was going beautifully until the spoon began to slip.", "delivery": "slight lift", "on_screen_text": "The spoon", "music_mood": "rising plucks", "duration_hint": 4.8, "pause_after_sec": 0.32},
    {"narration": "Luckily, it landed in a soft fold of the towel without a sound.", "delivery": "soft relief", "on_screen_text": "Safe landing", "music_mood": "soft pluck", "duration_hint": 6.2, "pause_after_sec": 0.40},
    {"narration": "Now, tucked inside that tiffin was one perfectly crisp piece of papad.", "delivery": "quiet delight", "on_screen_text": "Just one piece", "music_mood": "hushed strings", "duration_hint": 5.8, "pause_after_sec": 0.36},
    {"narration": "The boy took the tiniest bite from the tiniest corner.", "delivery": "almost a whisper", "on_screen_text": "Tiny bite", "music_mood": "near silence", "duration_hint": 5.1, "pause_after_sec": 0.55},
    {"narration": "And all the way at the last bench, a little head popped up.", "delivery": "a smile in the voice", "on_screen_text": "Perfect silence", "music_mood": "single pluck", "duration_hint": 6.3, "pause_after_sec": 0.42},
]
