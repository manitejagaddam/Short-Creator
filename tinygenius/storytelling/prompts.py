# ---------------------------------------------------------------------------
# Tiny Genius · Telugu bedtime storytelling (Section A)
# ---------------------------------------------------------------------------

TENGLISH = """Tell a Tiny Genius bedtime story in everyday Telugu (spoken naturally at home). Picture a child curled up beside you, listening with eyes closed. Use one warm third-person narrator for the events. The narrator can turn to the child briefly, as a parent does when sharing a little secret. This is the storyteller speaking, never a character's dialogue.

THE FIRST BREATH
Open by drawing the listener into a specific moment. In a discovery story, give the child something to picture, then ask one affectionate question ending in వచ్చాయో తెలుసా మీకు?, జరిగిందో తెలుసా మీకు? or the grammatically matching form. Avoid a bare exam question. Let the story itself answer. In a devotional story, begin with a sound, gesture or small detail from the source. You may save the invitation for a turn in the story. Use one direct invitation at most. Never ask for a reply.
Use this cadence, changing the subject and verb for the episode
నీళ్లన్నీ గ్లాసు లోపలే ఉన్నాయి కదా, మరి బయట ఈ చుక్కలన్నీ ఎక్కడి నుంచి వచ్చాయో తెలుసా మీకు?
neellanni glaasu lopale unnaayi kadaa, mari bayata ee chukkalanni ekkadi nunchi vachaayo telusa meeku?

HOW EACH LINE SHOULD SOUND
Say what happened as someone at home would tell it. Name the person again when two people could be meant by the same pronoun. Use the everyday Telugu expression for the whole idea. Never splice a translated English noun into a Telugu name or sacred form. Explain an unfamiliar name through its action, once.
Think in Telugu. Write narration in Telugu script, including names. English is optional. Use a familiar borrowed word in Telugu script only when it fits the period. Use everyday expressions such as చూసింది, తినలేదు and కాసేపటికి. Always use the full word ఒక (oka) when introducing one person or thing. Never shorten it to ఓ, ఒ, o or oo. Keep ఒక్క when it means just one.
Here is the rhythm of an ordinary thought followed by a small action
గ్లాసుకి ఎక్కడైనా చిన్న రంధ్రం ఉందేమో అనుకుంది. ఒక గుడ్డతో గ్లాసు బయటంతా తుడిచింది.
glaasuki ekkadainaa chinna randhram undemo anukundi. oka guddatho glaasu bayatantaa tudichindi.
Let each scene pick up a word, an object or a feeling from the last. When it helps, use అంతలో, కాసేపటికి, తీరా చూస్తే or మరి. Vary the rhythm. Follow a longer thought with a smaller one. One gentle repetition such as మెల్లగా మెల్లగా can make a movement audible.
Give every sentence a natural landing. Finish the thought with a living verb, a discovery or a softly told result. Never cut at చూసి, అనుకుని, వెళ్లి, కానీ or a trailing pause. For example, complete గ్లాసు తుడిచిన కాసేపటికే with మళ్లీ చిన్న చిన్న చుక్కలు మెరిశాయి. Use forms like వచ్చిందట or నిండిపోయిందట sparingly in traditional tales. Avoid a string of identical endings. Keep scientific explanations direct and accurate.
Use 85-110 spoken words total. Give each scene one or two complete, easy breaths. Let the last line settle on an image from the opening, now understood differently. End with a gentle full stop. No recap, moral, next-episode tease, generic goodnight or final quiz.

TELUGU AND TENGLISH
Finish narration first. Then spell the SAME words, in order, in subtitle_tenglish. Use natural lowercase Roman Telugu, spaces and plain punctuation. Match every ending and pause. Keep vachaayo telusa meeku and oka guddatho exactly when those words occur. No translation, diacritics, random capitals or extra words. Keep names consistent. The two examples above teach voice only. Never import their objects into another episode.

STORY
For discovery stories, establish the puzzling sight, follow a plausible guess and show what the child notices next. Explain the cause through that same sight. Close by returning to it. For history and sacred stories, follow the evidence in order. Let a real gesture or consequence carry the feeling. Never insert a fictional witness or experiment."""

# A long episode has its own word budget, mid-story quiz and ending.
LONG_TELUGU = """Tell one connected story to a Telugu-speaking child in a warm, steady third-person voice.
Use everyday Telugu in Telugu script. Think in Telugu first. Use familiar borrowed words only where natural.
Use ఒక (oka) in full. Name the actor whenever a pronoun could mean two people. Let a small detail cause the next action.
Use one or two complete sentences per scene. Close with a verb, never a dangling clause. No dialogue or quoted thoughts.
Write subtitle_tenglish after narration, matching every spoken word and pause in lowercase Roman Telugu.
Introduce an unfamiliar term by showing what it does. Follow the source order for history and sacred stories.
For a traditional story, name the deity and explain the form in simple words. Only use events supported by the source.
Keep one narrator and tense across all acts. No repeated introductions, recaps, moral or requests to subscribe."""

ACT_DIRECTION = {
    1: "Open on the problem in 8-12 words. Establish the place, the main subject and a clue. End with a consequence that demands a choice.",
    2: "Continue immediately from the previous consequence. In scene 4 ask one story-specific prediction aloud. Return the same question as quiz. In scene 5 show the answer, then follow its consequence.",
    3: "Resolve the opening problem. Let the listener recognize the clue in the last image. Return three short Tenglish cheat_sheet strings grounded in the evidence.",
}

TINY_DISCOVERY_RULES = """Let a child make a plausible guess before the answer. The listener can be that child. Use a correct observation or comparison to check the guess. Preserve real physics, counts and scale. Leave out unsupported facts, figures and unsafe demonstrations."""

TINY_DIRECTION = {
    "space": "space — Begin with one sight in the sky. Separate what seems to move from what actually moves. Make any comparison clearly a comparison.",
    "science": "science — Contrast two conditions. Explain the mechanism linking the change to the result. Never turn a coincidence into the cause.",
    "animals": "animals — Follow one animal in its habitat. Show what its behaviour helps it do. Avoid invented intentions or human speech.",
    "inventions": "inventions — Begin with a job that is hard to do. Follow one working part through the task and show what becomes easier.",
    "math": "math — Use a small fixed collection a child can count. Track every group, move and remainder. Give the listener time to guess, then verify the result visibly.",
    "history": "history — Anchor the opening in a real person, place or object. Follow a supported decision and its consequence. Distinguish legend from documented fact. No invented dates, motives, quotations, modern props or time travellers.",
    "devotional": (
        "DEVOTIONAL AND KRISHNA\n"
        "Retell only the assigned passage (this traditional story) in order. Tell it with the affection of a grandparent who knows this story by heart. "
        "Let the listener hear what happened before explaining an unfamiliar name through the person's role. "
        "Where the passage depicts Krishna as a child, use చిన్నికృష్ణుడు or కన్నయ్య naturally. Use an age-appropriate name in other episodes. "
        "Let warmth come from attention to a supported detail such as the size of his hands, a sound or a gesture. "
        "Slow down at a moment of kindness. Finish the last line on the source's final image.\n"
        "Use only the forms, actions, ages and attributes the passage supports. "
        "No invented thoughts, dialogue, miracles, modern comparisons, gore, spoilers or later characters."
    ),
}

TINY_FRUIT_SELLER_CADENCE = (
    "For the fruit seller episode alone, this is the desired cadence\n"
    "ఆమె చిన్ని కృష్ణుడి చేతుల నిండా పండ్లు పెట్టింది. మరి ఆమె బుట్ట దేనితో నిండిపోయిందో తెలుసా మీకు?\n"
    "ఆ పండ్ల బుట్ట నిండా బంగారం, రత్నాలు మెరిసిపోతున్నాయట."
)

TINY_SB10_PRE_BIRTH = (
    "For the sb10 arc only, before chapter 3 keep Krishna off screen. Depict one form at a time."
)

TINY_SB10_BHUDEVI = (
    "In chapter 1 segment 1 introduce Bhudevi (భూదేవి) as the goddess of the Earth. "
    "Establish her distress before she takes a cow's form (ఆవు రూపంలో). Depict one form at a time."
)

TINY_SOURCE_VERSE_RULE = (
    "When sb10 includes reference_only, or verse support is explicitly requested with a numbered reference, "
    "include source_verse on every scene. Use the integer label of a verse supporting that scene. "
    "For a grouped range use its first number. Use nondecreasing order, allowing adjacent scenes to share a supporting verse. "
    "Never invent, narrate or illustrate verse numbers. Otherwise omit source_verse entirely."
)

TINY_OUTPUT_CHECK = """OUTPUT
Use only title, scenes, takeaway, guess_prompt and cheat_sheet at the top level. Write a short, natural Roman Telugu title without underscores, specific to the opening clue. Each scene has only narration and subtitle_tenglish (each scene captures one visible instant for the illustrator; omit image_prompt — a dedicated illustrator writes all eight next). Omit source_verse entirely.
Provide a non-empty takeaway string summarizing the story, a non-empty guess_prompt question string, and cheat_sheet as a non-empty list of 2-3 short strings.
If voice_example_do_not_copy_plot is provided, study its warmth, cadence, and sentence endings ONLY — never reuse its objects, characters, setting, or plot.
Before returning JSON, listen to the ending of each line in your head. Would the thought feel complete if the page turned there? Then read the eight lines as one story. Rewrite any abrupt ending and update its Tenglish too. Fix unnatural Telugu, any missing cause or unsupported detail, and mismatches in the captions. Check the spoken total and scene count."""

TINY_OUTPUT_CHECK_WITH_VERSE = """OUTPUT
Use only title, scenes, takeaway, guess_prompt and cheat_sheet at the top level. Write a short, natural Roman Telugu title without underscores, specific to the opening clue. Each scene has only narration, subtitle_tenglish and source_verse (each scene captures one visible instant for the illustrator; omit image_prompt — a dedicated illustrator writes all eight next).
Provide a non-empty takeaway string summarizing the story, a non-empty guess_prompt question string, and cheat_sheet as a non-empty list of 2-3 short strings.
If voice_example_do_not_copy_plot is provided, study its warmth, cadence, and sentence endings ONLY — never reuse its objects, characters, setting, or plot.
Before returning JSON, listen to the ending of each line in your head. Would the thought feel complete if the page turned there? Then read the eight lines as one story. Rewrite any abrupt ending and update its Tenglish too. Fix unnatural Telugu, any missing cause or unsupported detail, and mismatches in the captions. Check the spoken total, scene count and verse support."""

VOICE_EXAMPLE_TINY_DISCOVERY = [
    {"narration": "నీళ్లన్నీ గ్లాసు లోపలే ఉన్నాయి కదా, మరి బయట ఈ చుక్కలన్నీ ఎక్కడి నుంచి వచ్చాయో తెలుసా మీకు?", "subtitle_tenglish": "neellanni glaasu lopale unnaayi kadaa, mari bayata ee chukkalanni ekkadi nunchi vachaayo telusa meeku?"},
    {"narration": "ఒక చిన్నారి కూడా ఇలాగే ఆశ్చర్యపోయి, తన చల్లటి నీళ్ల గ్లాసుని ఇటూ అటూ తిప్పి చూసింది.", "subtitle_tenglish": "oka chinnaari koodaa ilaage aascharyapoyi, tana challati neella glaasuni itoo atoo tippi choosindi."},
    {"narration": "గ్లాసుకి ఎక్కడైనా చిన్న రంధ్రం ఉందేమో అనుకుంది. ఒక గుడ్డతో గ్లాసు బయటంతా తుడిచింది.", "subtitle_tenglish": "glaasuki ekkadainaa chinna randhram undemo anukundi. oka guddatho glaasu bayatantaa tudichindi."},
    {"narration": "తుడిచిన కాసేపటికే, గ్లాసు చుట్టూ మళ్లీ చిన్న చిన్న చుక్కలు మెరిశాయి.", "subtitle_tenglish": "tudichina kaasepatike, glaasu chuttoo malli chinna chinna chukkalu merisaayi."},
    {"narration": "ఈసారి ఆ చిన్నారి ఇంకొక గ్లాసులో మామూలు నీళ్లు పోసి, పక్కనే పెట్టింది.", "subtitle_tenglish": "eesaari aa chinnaari inkoka glaasulo maamoolu neellu posi, pakkane pettindi."},
    {"narration": "కాసేపయ్యాక రెండింటినీ తాకి చూస్తే, చల్లటి గ్లాసు ఒక్కటే తడిగా ఉంది.", "subtitle_tenglish": "kaasepayyaaka rendintinee taaki chooste, challati glaasu okkate tadigaa undi."},
    {"narration": "మన చుట్టూ ఉన్న గాలిలో నీటి ఆవిరి ఉంటుంది కదా. అది మన కంటికి కనిపించదు.", "subtitle_tenglish": "mana chuttoo unna gaalilo neeti aaviri untundi kadaa. adi mana kantiki kanipinchadu."},
    {"narration": "ఆ ఆవిరి చల్లటి గ్లాసుకి తగిలి నీటి చుక్కలుగా మారింది. ఆ చుక్కలే గ్లాసు బయట ముత్యాల్లా మెరిశాయి.", "subtitle_tenglish": "aa aaviri challati glaasuki tagili neeti chukkalugaa maarindi. aa chukkale glaasu bayata mutyaallaa merisaayi."},
]

VOICE_EXAMPLE_TINY_DEVOTIONAL = [
    {"narration": "ఒక రోజు పండ్లు అమ్ముకుంటూ వెళ్తున్న ఒక అవ్వ పిలుపు చిన్ని కృష్ణుడి చెవిన పడిందట.", "subtitle_tenglish": "oka roju pandlu ammukuntoo veltunna oka avva pilupu chinni krishnudi chevina padindata."},
    {"narration": "అవ్వ పిలుపు వినగానే మన కన్నయ్యకి కూడా ఆ పండ్లు తినాలని అనిపించింది.", "subtitle_tenglish": "avva pilupu vinagaane mana kannayyaki koodaa aa pandlu tinaalani anipinchindi."},
    {"narration": "పండ్లకి బదులుగా అవ్వకి ఇవ్వడానికి, తన రెండు చేతుల నిండా ధాన్యం తీసుకున్నాడు.", "subtitle_tenglish": "pandlaki badulugaa avvaki ivvadaaniki, tana rendu chetula nindaa dhaanyam teesukunnaadu."},
    {"narration": "ఆ గింజలన్నీ పట్టుకుని, అవ్వ దగ్గరికి గబగబా బయలుదేరాడు మన కన్నయ్య.", "subtitle_tenglish": "aa ginjalanni pattukuni, avva daggariki gabagabaa bayaluderaadu mana kannayya."},
    {"narration": "అలా వెళ్తుంటే, ఆ బుజ్జి వేళ్ల మధ్య నుంచి గింజలు ఒక్కొక్కటిగా జారిపోయాయి.", "subtitle_tenglish": "alaa veltunte, aa bujji vella madhya nunchi ginjalu okkokkatigaa jaaripoyaayi."},
    {"narration": "తీరా అవ్వ దగ్గరికి చేరేసరికి, ఆ చిన్ని చేతుల్లో కొన్ని గింజలే మిగిలాయి.", "subtitle_tenglish": "teeraa avva daggariki cheresariki, aa chinni chetullo konni ginjale migilaayi."},
    {"narration": "అవ్వ మాత్రం కన్నయ్య చేతుల నిండా పండ్లు పెట్టింది. మరి అవ్వ బుట్ట దేనితో నిండిపోయిందో తెలుసా మీకు?", "subtitle_tenglish": "avva maatram kannayya chetula nindaa pandlu pettindi. mari avva butta denitho nindipoyindo telusa meeku?"},
    {"narration": "అలా మన కన్నయ్య చేతులు పండ్లతో నిండితే, ఆ అవ్వ బుట్టంతా బంగారంతోనూ రత్నాలతోనూ నిండిపోయిందట.", "subtitle_tenglish": "alaa mana kannayya chetulu pandlatho nindithe, aa avva buttantaa bangaaramthonoo ratnaalathonoo nindipoyindata."},
]
