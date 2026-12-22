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
                "Four princes",
                "In Ayodhya Dasharatha welcomes four sons. Follow Rama and Lakshmana as their bond grows.",
            ),
            (
                "A sage at the palace",
                "Vishwamitra asks Rama to protect his sacred rites. Rama and Lakshmana leave home under his guidance.",
            ),
            (
                "The forest vigil",
                "While Vishwamitra performs the rites the brothers stand guard and keep the ceremony safe.",
            ),
            (
                "The bow of Mithila",
                "At King Janaka's court Rama lifts Shiva's great bow. It breaks as he strings it. Rama and Sita marry.",
            ),
            (
                "An interrupted coronation",
                "Ayodhya prepares for Rama's coronation. Kaikeyi asks Dasharatha to honour two promises. Bharata will be king and Rama must leave for fourteen years.",
            ),
            (
                "The forest road",
                "Rama honours the promise. Sita and Lakshmana choose to accompany him. They leave the palace for the forest.",
            ),
            (
                "The sandals",
                "Bharata seeks Rama at Chitrakuta. Rama keeps his promise. Bharata takes Rama's sandals to represent him until his return.",
            ),
            (
                "The forest cottage",
                "The three reach Panchavati by the Godavari. Lakshmana builds a cottage and the family makes a home there.",
            ),
            (
                "The golden deer",
                "Maricha appears as a golden deer. Rama follows it away from the cottage. A cry leads Lakshmana away too.",
            ),
            (
                "An empty cottage",
                "Ravana takes Sita to Lanka. Jatayu tries to defend her. Rama and Lakshmana return to an empty home. Avoid graphic details.",
            ),
            (
                "A bird's last message",
                "Jatayu tells Rama what happened and points him south. Honour his courage without depicting injury.",
            ),
            (
                "Shabari's welcome",
                "Shabari welcomes the brothers with forest fruits and directs them towards Sugriva at Rishyamukha.",
            ),
            (
                "An unexpected ally",
                "Hanuman meets the brothers and introduces them to Sugriva. A friendship forms and a search for Sita begins.",
            ),
            (
                "The ring",
                "Rama entrusts Hanuman with a ring that Sita will recognise. The search party reaches the ocean.",
            ),
            (
                "The leap",
                "Jambavan reminds Hanuman of his strength. Hanuman leaps across the ocean to Lanka on Rama's mission.",
            ),
            (
                "The Ashoka grove",
                "Hanuman finds Sita in the Ashoka grove. Rama's ring restores hope. Sita sends a jewel back with Hanuman.",
            ),
            (
                "News at last",
                "Hanuman returns with Sita's jewel. Rama recognises it and prepares to bring her home.",
            ),
            (
                "Building a bridge",
                "With Nala's guidance Rama's allies build a crossing to Lanka. Many small contributions make the crossing possible.",
            ),
            (
                "The mountain of herbs",
                "Lakshmana needs a healing herb. Hanuman cannot identify it and brings the mountaintop so the healer can choose. No medical instructions.",
            ),
            (
                "The end of Ravana's rule",
                "Rama overcomes Ravana. Vibhishana becomes king of Lanka. Focus on peace and Sita's freedom without violence.",
            ),
            (
                "The return to Ayodhya",
                "The fourteen years end. Rama, Sita and Lakshmana return. Bharata returns the sandals. End with the coronation and the reunited family.",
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


def already_today(episodes, day):
    return any(
        chapter(e)
        and e.get("youtube_url")
        and str(
            e.get("youtube_uploaded_at")
            or e.get("last_uploaded_at")
            or e.get("scheduled_date")
        )[:10]
        == day.isoformat()
        for e in episodes
    )


def next_topic(episodes, day, bank=None, *, start=1):
    episodes = [ep for ep in episodes if not chapter(ep).get("library")]
    if already_today(episodes, day):
        return None
    index = next_index(episodes, start)
    if any(chapter(e).get("index") == index for e in episodes):
        return None
    if bank and str(index) in bank:
        return bank[str(index)]["topic_reference"]
    return topic_at(index, episodes, day)


def next_index(episodes, start=1):
    published = {
        chapter(e)["index"] for e in episodes if chapter(e) and e.get("youtube_url")
    }
    index = start
    while index in published:
        index += 1
    return index


def topic_at(index, episodes, day):
    from core.topics import fetch, key

    if index < 1:
        raise ValueError("Chapter indexes start at one")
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
        arc, position, length = "krishna-leela", index, len(KRISHNA)
    else:
        offset = index - len(KRISHNA) - 1
        for week, (deity, (_, stories)) in enumerate(WEEKLY_STORIES.items()):
            length = len(stories)
            if length not in (7, 14, 21):
                raise ValueError("An arc must contain one, two or three complete weeks")
            if offset < length:
                break
            offset -= length
        else:
            cycle, offset = divmod(offset, 7)
            week, length = cycle + len(WEEKLY_STORIES), 7
        deity, look = WEEKLY[week % len(WEEKLY)]
        arc, position = f"{deity.lower()}-{week + 1}", offset + 1
        if deity == "Rama" and length == 21:
            look = "divine blue-skinned prince with a bow, " + (
                "royal silk attire"
                if position <= 5 or position == 21
                else "simple forest robes"
            )
        if week < len(WEEKLY_STORIES):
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
    if item.get("arc") == "sb10" and item["source_chapter"] < 3:
        return ("Respectful Indian devotional painting of this scene before Krishna's birth. "
                "Depict only the named participants in ancient attire. ")
    return (
        f"When visible, {item['deity']} is depicted as {item['appearance']}. "
        "Respectful Indian devotional painting, one continuous character design. "
    )
