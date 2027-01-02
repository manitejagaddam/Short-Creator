"""Shared bedtime voice direction for Zinker Shorts and Manga (Sections B & C)."""
import re

VOICE = """Tell a cosy bedtime story in plain spoken English for Indian students and families. Use one warm third-person narrator. Tell it as a friend sharing a funny incident after school. Keep the listener close to one person and one small wish. No character dialogue. Keep the humour small, affectionate and easy to hear.
Start with one familiar thing that is just a little unusual. Let the listener in on it with an opening such as Do you know why ...? or Have you ever wondered ...? Complete that question with a detail specific to this story. If the first picture already feels inviting, open with a gentle observation instead. Use at most one question and let the events answer it.
Read the story as a whole before dividing it into scenes. Let the next sentence pick up an object, a sound or a wish from the last. Alternate a flowing sentence with a shorter, quieter one. Put the detail worth remembering near the end of the sentence. Use an ordinary detail from this episode. If two people share the scene, name their roles so the listener always knows who acted.
Give each line its own soft landing. Finish the action or thought before the pause. Avoid fragments, trailing dots, repeated Then he openings and strings of action reports. Create curiosity through what just happened. Never cut a sentence in half to make the listener wait.
Use everyday verbs, clear pronouns and at most 23 words per sentence. No first-person narration, proper names, quoted speech, role labels, forced slang or instructions to the listener. A listener with eyes closed should understand the whole story.
Let one ordinary detail return with a new meaning. End on the smallest visible or audible sign of the surprise. Let the last sentence settle with a full stop, as if closing the book with a smile. No shouted punchline, moral, recap, explanation of the joke, generic goodnight or promise of another episode."""

LONG_VOICE = """Tell one funny incident in everyday spoken Indian English. Use a steady third-person narrator throughout.
Stay with one ordinary person and a goal the listener understands. A sensible choice should cause the next complication.
Treat the characters kindly. Let the listener spot a small clue before the character does. Avoid dialogue, names and forced slang.
Make each sentence easy to hear in one breath. Replace an unclear pronoun with a role. Give each thought a complete ending.
Continue across acts without restarting. Only the final act reveals why the first detail mattered. End on the visible reaction."""

SHORT = VOICE


MODE_DIRECTION = {
    "daily_short": "daily_short — An ordinary shortcut works for a reason the student never expected. Tell the discovery with a smile in the voice.",
    "cringe_tease": "cringe_tease — A small attempt to look impressive gives the student away. Let the student keep their dignity. No bullying or public humiliation.",
    "comedy_long": "comedy_long — Keep it a Short. Each attempted fix physically changes the same object. Track its condition carefully so the last change pays off the first.",
}


def review(lines):
    """Return one concrete edit for the existing writer retry."""
    for line in lines:
        if re.search(r"\b(?:I|me|we|us|my|mine|our|ours|myself|ourselves)\b", line, re.I):
            return "Keep the narrator outside the story. Retell first-person thoughts in third person."
        # Catch quoted spoken dialogue (3+ words or ending with sentence punctuation)
        # and explicit role labels ("Speaker:"), while allowing harmless 1-2 word
        # air-quoted terms (e.g. a "shortcut" or 'VIP') in third-person narration.
        if re.search(
            r'["“][^"”\n]*(?:[.!?]|(?:\S+\s+){2,}\S+)["”]'
            r'|(?:^|\s)[‘\'][^\'’\n]*(?:[.!?]|(?:\S+\s+){2,}\S+)[’\'](?=\s|$|[.,!?])'
            r'|^\w+\s*:',
            line,
        ):
            return "Retell the exchange indirectly in the narrator's voice. Remove quoted lines and labels."
        if any(len(sentence.split()) > 23 for sentence in re.split(r"[.!?]+", line)):
            return "Break long sentences into short spoken thoughts. Keep the cause and result clear."
    if sum(len(line.split()) for line in lines) > 135:
        return "Trim to one connected 80-115 word story. Remove side plots and repeated reactions."
    if lines and re.search(
        r"\b(?:the moral|lesson learned|learned (?:a valuable lesson|that)|"
        r"realized that sometimes|everyone (?:burst into laughter|learned)|"
        r"like and subscribe|follow for more|comment below)\b", lines[-1], re.I
    ):
        return "End on the funny discovery itself. Remove the lesson, audience reaction or request."
    return None
