"""Publication-driven devotional arcs. Only confirmed Shorts advance the plot."""

# Childhood episodes in Bhagavata Purana, Canto 10. Each entry is an original story brief.
KRISHNA = (
    (
        3,
        "A light in Mathura",
        "In a locked room Devaki and Vasudeva welcome Krishna. The doors open and a father sets out to protect his newborn.",
    ),
    (
        3,
        "A path through the Yamuna",
        "Vasudeva carries the baby through rain. Shesha shelters them and the Yamuna opens a path to Gokula. He leaves Krishna with Yashoda.",
    ),
    (
        5,
        "A village wakes up",
        "In Gokula Nanda celebrates the child. Neighbours bring gifts. Contrast the stormy night with a courtyard full of joy.",
    ),
    (
        7,
        "The cart that tipped",
        "At a celebration baby Krishna kicks his feet. A heavy cart overturns. Only the children saw how it moved. Everyone finds him safe.",
    ),
    (
        7,
        "The day the sky turned brown",
        "A whirlwind called Trinavarta carries Krishna away. He becomes too heavy to carry and the villagers find him safe. Show reunion, no injury.",
    ),
    (
        8,
        "Two little names",
        "Garga visits the cow shelter in secret to name the brothers. The children receive the names Krishna and Balarama. Their parents glimpse an extraordinary future.",
    ),
    (
        8,
        "The butter that went missing",
        "The neighbours complain to Yashoda about missing butter. Pots hung high cannot stop Krishna. He shares it with monkeys. End with Yashoda trying not to smile.",
    ),
    (
        8,
        "A universe in a tiny mouth",
        "The children report Krishna ate earth. Yashoda looks inside his mouth and sees worlds, Gokula and herself. Wonder gives way to a mother's love.",
    ),
    (
        9,
        "Two fingers short",
        "Yashoda leaves her churning to save boiling milk. After Krishna breaks the pot, she tries to tie him to a mortar. Each rope falls two fingers short until he yields to her love.",
    ),
    (
        10,
        "The two trees",
        "Krishna crawls between twin arjuna trees. The mortar catches, the trees fall and two celestial beings are freed. End with his father untying him.",
    ),
    (
        11,
        "The fruit seller's basket",
        "Krishna runs to a fruit seller. Grain slips through his little hands. She gives him fruit anyway. Her basket fills with jewels.",
    ),
    (
        11,
        "A new home in Vrindavan",
        "The elders seek a safer home for the children. The families travel in carts to Vrindavan. Krishna and Balarama start tending calves.",
    ),
    (
        16,
        "The river and Kaliya",
        "Kaliya has poisoned the river. Krishna dances on the serpent's hoods. The serpent leaves and the river is safe again. Focus on mercy.",
    ),
    (
        25,
        "Shelter under Govardhan",
        "When heavy rain threatens the village Krishna lifts Govardhan hill on one hand. Families and cattle shelter for seven days. Echo the infant once sheltered from rain now sheltering everyone.",
    ),
)

# A new weekly subject follows the two-week opening serial.
WEEKLY = (
    ("Rama", "royal blue skin, bow and quiver, forest robes"),
    ("Durga", "radiant multi-armed goddess, red sari, golden crown, trident and lion"),
    (
        "Ganesha",
        "elephant head, one tusk, round belly, golden dhoti and mouse companion",
    ),
    ("Hanuman", "monkey face, curved tail, golden mace and saffron cloth"),
    ("Shiva", "ash-blue skin, crescent in matted hair, trident and rudraksha beads"),
    ("Vishnu", "blue skin, four arms bearing conch, disc, lotus and mace"),
)


# The first two weekly arcs have an ordered plot rather than general search pages.
WEEKLY_STORIES = {
    "Rama": (
        "https://carlos.emory.edu/htdocs/ODYSSEY/SOUTHASIA/ramayana.html",
        (
            (
                "The prince of Ayodhya",
                "Introduce Rama as the prince of Ayodhya. At Mithila he lifts Shiva's bow and wins Sita's hand.",
            ),
            (
                "The promise",
                "Rama leaves the palace to honour his father's promise. Sita and Lakshmana join him for fourteen years in the forest.",
            ),
            (
                "The golden deer",
                "A golden deer draws Rama away. Ravana takes Sita to Lanka. Rama returns to an empty hut and begins searching.",
            ),
            (
                "A ring for Sita",
                "Hanuman joins the search. Rama trusts him with a ring so Sita will recognise her rescuer's messenger.",
            ),
            (
                "Across the ocean",
                "Hanuman reaches Lanka and finds Sita in the Ashoka grove. She recognises the ring and hope returns.",
            ),
            (
                "The bridge",
                "Rama and his allies face the ocean separating them from Lanka. Working together, they build a bridge and cross it.",
            ),
            (
                "Home to Ayodhya",
                "Rama defeats Ravana without graphic detail. Rama, Sita and Lakshmana return home and the long wait in Ayodhya ends.",
            ),
        ),
    ),
    "Durga": (
        "https://www.lakshminarayanlenasia.com/downloads/DurgaSaptashati_DeviMahatmyamEnglish.pdf",
        (
            (
                "When the gods sought help",
                "Mahishasura drives the gods from their home. Their radiance comes together and the Goddess appears.",
            ),
            (
                "The gifts of the gods",
                "The gods offer the Goddess their emblems and weapons. She rides a lion to confront Mahishasura.",
            ),
            (
                "The changing shapes",
                "Mahishasura changes shape repeatedly. Durga remains steady and overcomes him. Peace returns. Use symbolic shadows only.",
            ),
            (
                "A promise remembered",
                "When Shumbha and Nishumbha seize power the gods remember the Goddess and seek her help again.",
            ),
            (
                "The arrival of Kali",
                "As Chanda and Munda approach, Kali emerges from the Goddess and stops them. Portray courage with light and silhouettes.",
            ),
            (
                "Raktabija and the multiplying shadows",
                "As a traditional retelling, frame the danger through a frightened village praying to Durga. Every drop from Raktabija reaching earth creates another foe. At Chandika's direction Kali prevents the drops reaching earth, and the Goddess overcomes Raktabija. Show only multiplying shadows fading and families returning outside. No gore or graphic detail.",
            ),
            (
                "The return of peace",
                "After Nishumbha falls, the Goddess draws her manifestations back into herself and defeats Shumbha. The gods offer thanks. End with the village at peace.",
            ),
        ),
    ),
}


def chapter(ep):
    return (ep.get("topic_reference") or {}).get("chapter") or {}


def next_topic(episodes, day):
    from core.topics import fetch, key

    if any(
        chapter(e)
        and e.get("youtube_url")
        and str(
            e.get("youtube_uploaded_at")
            or e.get("last_uploaded_at")
            or e.get("scheduled_date")
        )[:10]
        == day.isoformat()
        for e in episodes
    ):
        return None
    published = {
        chapter(e)["index"] for e in episodes if chapter(e) and e.get("youtube_url")
    }
    index = 1
    while index in published:
        index += 1
    if any(chapter(e).get("index") == index for e in episodes):
        return None  # An earlier slot owns this chapter, including a failed render.
    if index <= len(KRISHNA):
        number, title, angle = KRISHNA[index - 1]
        age = (
            "newborn wrapped in golden cloth"
            if index <= 3
            else (
                "crawling toddler in yellow silk"
                if index <= 11
                else "young cowherd in yellow dhoti with flute"
            )
        )
        deity = "Krishna"
        look = f"divine {age}, deep blue skin, dark curls, soft golden halo"
        if index > 6:
            look += ", single peacock feather"
        topic = dict(
            title=title,
            angle=angle,
            category="devotional",
            score=100,
            published=None,
            url=f"https://vedabase.io/en/library/sb/10/{number}/",
        )
        arc, position, length = "krishna-leela", index, 14
    else:
        week, offset = divmod(index - 15, 7)
        deity, look = WEEKLY[week % len(WEEKLY)]
        arc, position, length = f"{deity.lower()}-{week + 1}", offset + 1, 7
        if week < len(WEEKLY_STORIES) and deity in WEEKLY_STORIES:
            url, arc_stories = WEEKLY_STORIES[deity]
            title, angle = arc_stories[offset]
            topic = dict(
                title=title,
                angle=angle,
                category="devotional",
                score=100,
                published=None,
                url=url,
            )
        else:
            used = {
                key((e.get("topic_reference") or {}).get("title")) for e in episodes
            }
            choices = fetch("devotional", used, day, subject=deity)
            if not choices:
                raise ValueError("No usable source")
            topic = choices[0]
    prior = next((e for e in episodes if chapter(e).get("index") == index - 1), None)
    topic["chapter"] = dict(
        index=index,
        arc=arc,
        position=position,
        length=length,
        deity=deity,
        appearance=look,
        previous=(
            prior["topic_reference"]["angle"][:280] if prior and position > 1 else ""
        ),
    )
    return topic


def art_direction(topic):
    item = topic.get("chapter")
    if not item:
        return ""
    return (
        f"When visible, {item['deity']} is depicted as {item['appearance']}. "
        "Respectful Indian devotional painting, one continuous character design. "
    )
