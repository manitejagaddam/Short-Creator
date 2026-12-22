"""Shared voice direction for Zinker's writers and script review."""
import re

VOICE = """Tell one funny story in plain spoken English, the way you would tell a friend
what happened yesterday. Use one warm third-person narrator. No character voices, quoted
speech, names, role labels, forced slang or written notes the listener must read.
Start with a person doing something odd in a familiar place. Make their reason clear.
Follow one small problem, a choice, its consequence and one surprising but believable payoff.
Let the listener guess wrong for a good reason. Bring back an ordinary detail from the opening
so the last line changes what it meant. Stop there. Never explain the joke or add a moral.
Use short everyday verbs and contractions. Keep pronouns clear when two people act.
Vary the rhythm. Tell us why each thing happens, not a list of poses or camera directions.
Read it aloud once in your head. A listener with eyes closed should follow it the first time."""

SHORT = VOICE + """
Aim for 80-115 words across eight connected scenes. Most sentences take one breath.
Give each scene one new event. Keep the same people and problem all the way through.
Example of timing only: Every morning a boy ran after the school bus. One morning the
driver waited for him. The boy ran right past it. He was on the school running team.
Make up a different situation. Never copy this example. Use Narrator and STORY on every beat."""


def review(lines):
    """Return one concrete edit for the existing writer retry."""
    for line in lines:
        if re.search(r'["“”]|(?:^|\s)[‘\'][^\n]+?[’\'](?:\s|$)|^\w+\s*:', line):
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
