"""Serial and panel direction for Zinker Originals."""

PANEL_DIRECTION = (
    "One full-bleed colour manga panel. Match the supplied reference for face, hair, clothing and palette. "
    "Keep the recurring prop the same size and colour. Let eyes and hands point to the clue. "
    "Use crisp navy contours, warm cel shading and teal shadows against a simple background. "
    "Keep faces and the clue inside the middle 75 percent of the width and above the bottom quarter. "
    "No lettering, numbers, logos, speech balloons, grids or borders."
)

MANGA_RETRY = (
    "Return one complete JSON object with only title and lines. Supply eight different drawable sentences totalling 85-110 words. "
    "Repair the reported defect while preserving beat, previous continuity and the untouched next_beat. "
    "Keep a single storyteller. Make each decision follow from the previous panel and close on a visible echo of the first clue. "
    "Output JSON only."
)
