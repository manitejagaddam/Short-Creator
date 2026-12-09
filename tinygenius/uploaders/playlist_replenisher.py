"""Independent per-playlist catalog shaper & LLM auto-replenisher (`openai/gpt-oss-120b`).

Supports 6 daily spaced slots (07:30, 10:30, 13:30, 16:30, 19:00, 21:00 IST):
  1. Devotional & Sacred Indian Stories (storybook_ai, NO mascot)
  2. Indian History, Legends & World Wonders (storybook_ai, NO mascot)
  3. Amazing Animals & Cool Inventions (hybrid_story_explainer, NO mascot)
  4. Science & Everyday Mysteries (explainer_mascot, Mascot ON)
  5. Space & Cosmic Adventures (explainer_mascot, Mascot ON)
  6. Magical Mathematics & Brain Tricks (explainer_mascot, Mascot ON)

Whenever ANY single playlist runs low (`pending <= min_pending`), it independently
uses Groq `openai/gpt-oss-120b` (with Gemini fallback) to generate Volume N+1
without waiting on the other 5 playlists.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tinygenius.content_brain import load_brain  # noqa: E402
from tinygenius.llm_router import extract_json_payload, generate_text_best  # noqa: E402
from tinygenius.pipeline_logger import get_ist_now, get_logger, log_event  # noqa: E402

EPISODES_FILE = ROOT_DIR / "data" / "episodes_status.json"
PLAYLISTS_FILE = ROOT_DIR / "data" / "playlists.json"

SERIES_TRACKS: list[dict[str, Any]] = [
    {
        "series_key": "devotional_stories",
        "series": "Series 1: Sacred Devi Maa & Indian God Stories",
        "playlist_name": "Tiny Genius: Sacred Devi Maa & Indian God Stories",
        "slot": "slot_1_0730",
        "publish_time_ist": "07:30",
        "visual_mode": "storybook_ai",
        "use_mascot": False,
        "description": (
            "Inspiring, family-friendly devotional stories of Devi Maa (Durga, Saraswati, Lakshmi), "
            "Ganesha, Krishna, Hanuman, and sacred Indian legends filled with courage and kindness."
        ),
    },
    {
        "series_key": "indian_history_wonders",
        "series": "Series 2: Indian History, Legends & World Wonders",
        "playlist_name": "Tiny Genius: Indian History, Legends & World Wonders",
        "slot": "slot_2_1030",
        "publish_time_ist": "10:30",
        "visual_mode": "storybook_ai",
        "use_mascot": False,
        "description": (
            "Journey through ancient India, brave queens, Harappa, Kailasa Temple, Petra, Pyramids, "
            "and timeless world wonders in 45-second Tiny Genius Shorts!"
        ),
    },
    {
        "series_key": "animals_inventions",
        "series": "Series 3: Amazing Animals & Cool Inventions",
        "playlist_name": "Tiny Genius: Amazing Animals & Cool Inventions",
        "slot": "slot_3_1330",
        "publish_time_ist": "13:30",
        "visual_mode": "hybrid_story_explainer",
        "use_mascot": False,
        "description": (
            "Wild animal superpowers and the accidental inventions that changed human life forever, "
            "told in crisp 45-second Tiny Genius Shorts!"
        ),
    },
    {
        "series_key": "science_mysteries",
        "series": "Series 4: Science & Everyday Mysteries",
        "playlist_name": "Tiny Genius: Science & Everyday Mysteries",
        "slot": "slot_4_1630",
        "publish_time_ist": "16:30",
        "visual_mode": "explainer_mascot",
        "use_mascot": True,
        "description": (
            "Why do lakes freeze only on top? Why do tummies growl and skies turn blue? "
            "Explore animated science diagrams with Tiny Genius!"
        ),
    },
    {
        "series_key": "space_cosmos",
        "series": "Series 5: Space & Cosmic Adventures",
        "playlist_name": "Tiny Genius: Space & Cosmic Adventures",
        "slot": "slot_5_1900",
        "publish_time_ist": "19:00",
        "visual_mode": "explainer_mascot",
        "use_mascot": True,
        "description": (
            "Blast off across orbits, black holes, Chandrayaan-3, and planets with animated visual "
            "explainers for young space explorers!"
        ),
    },
    {
        "series_key": "magical_math",
        "series": "Series 6: Magical Mathematics & Brain Tricks",
        "playlist_name": "Tiny Genius: Magical Mathematics & Brain Tricks",
        "slot": "slot_6_2100",
        "publish_time_ist": "21:00",
        "visual_mode": "explainer_mascot",
        "use_mascot": True,
        "description": (
            "How did 10-year-old Gauss add 1 to 100 in seconds? Visual math magic, geometry tricks, "
            "and number mysteries made effortless for kids!"
        ),
    },
]

TRACK_BY_KEY = {t["series_key"]: t for t in SERIES_TRACKS}
TRACK_BY_SLOT = {t["slot"]: t for t in SERIES_TRACKS}
SLOT_TIME_MAP = {t["slot"]: tuple(int(x) for x in t["publish_time_ist"].split(":")) for t in SERIES_TRACKS}
SLOT_TIME_MAP["morning"] = (7, 30)
SLOT_TIME_MAP["afternoon"] = (16, 30)

DEVOTIONAL_STARTER_EPISODES: list[dict[str, Any]] = [
    {
        "title": "Maa Durga & The Ten Radiant Weapons of Courage!",
        "hook": "How did peaceful Devi Maa receive a trident, lotus, and lion to protect the entire universe?",
        "takeaway": "When every good force unites with courage inside us, even the biggest darkness fades away!",
        "visual_idea": "Radiant golden Maa Durga seated gracefully upon a gentle lion surrounded by glowing divine lotuses",
        "youtube_title": "🦁 How Maa Durga Protected the Universe With Courage! #shorts",
        "youtube_tags": ["maa durga story for kids", "devi maa stories", "indian devotional stories", "navratri story", "kids indian mythology"],
    },
    {
        "title": "How Little Ganesha Won the Cosmic Race With Wisdom!",
        "hook": "Kartikeya flew around the whole Earth in a flash—yet Little Ganesha won the race without leaving home!",
        "takeaway": "True wisdom sees the whole universe inside the love of your parents and family.",
        "visual_idea": "Cute joyful Little Ganesha circling smiling Shiva and Parvati under starry Kailash peaks",
        "youtube_title": "🐘 How Little Ganesha Won a Cosmic Race in Seconds! #shorts",
        "youtube_tags": ["ganesha story for kids", "ganesh chaturthi story", "indian god stories", "kids devotional", "wise stories"],
    },
    {
        "title": "Saraswati Maa & The Sacred River of Music and Books!",
        "hook": "Why is Goddess Saraswati always pictured holding a Veena beside a gentle snow-white swan?",
        "takeaway": "Just like a swan separates milk from water, true learning helps us choose kindness and truth!",
        "visual_idea": "Serene Saraswati Maa playing golden Veena on a blooming white lotus beside a graceful swan",
        "youtube_title": "🎶 Why Saraswati Maa Sits With a Swan & Veena! #shorts",
        "youtube_tags": ["saraswati maa story", "goddess saraswati kids", "devi maa story", "vasant panchami", "indian stories"],
    },
    {
        "title": "Baby Hanuman Who Thought the Glowing Sun Was a Mango!",
        "hook": "Wait—what happened when tiny Baby Hanuman got hungry and leaped straight toward the rising Sun?!",
        "takeaway": "Fearless curiosity is super strong—and wise teachers help us aim that power for good!",
        "visual_idea": "Adorable glowing Baby Hanuman leaping joyfully through rosy morning clouds toward the golden Sun",
        "youtube_title": "☀️ When Baby Hanuman Leaped to Grab the Sun! #shorts",
        "youtube_tags": ["hanuman story for kids", "bal hanuman", "indian mythology kids", "devotional shorts", "ramayana stories"],
    },
    {
        "title": "Little Krishna & The Entire Universe Inside His Mouth!",
        "hook": "Mother Yashoda asked Little Krishna to open his mouth—and gasped at what was shining inside!",
        "takeaway": "The greatest wonders can hide in the smallest, sweetest moments of everyday life!",
        "visual_idea": "Smiling Mother Yashoda peeking into Little Krishna's mouth filled with swirling galaxies and stars",
        "youtube_title": "✨ When Mother Yashoda Saw the Universe in Krishna's Mouth! #shorts",
        "youtube_tags": ["krishna story for kids", "bal krishna", "yashoda krishna story", "indian devotional stories", "janmashtami story"],
    },
    {
        "title": "Lakshmi Maa & The Legend of the Glowing Lotus Lamps!",
        "hook": "Why do millions of glowing diyas welcome Lakshmi Maa on Diwali night across India?",
        "takeaway": "Light, cleanliness, and sharing happily with others invite joy and abundance into any home!",
        "visual_idea": "Graceful Lakshmi Maa rising upon a luminous pink lotus surrounded by warm floating Diwali diyas",
        "youtube_title": "🪔 Why Glowing Diyas Welcome Lakshmi Maa! #shorts",
        "youtube_tags": ["lakshmi maa story", "diwali story for kids", "devi maa stories", "indian culture kids", "tiny genius"],
    },
    {
        "title": "Shiva's Crescent Moon & How the River Ganga Landed Softly!",
        "hook": "If a giant heavenly river crashed down from space, why didn't it wash away the Earth?!",
        "takeaway": "Patient strength softens even the wildest storm into a gentle gift that feeds the whole world!",
        "visual_idea": "Calm Lord Shiva under a glowing crescent moon catching sparkling blue Ganga streams in golden light",
        "youtube_title": "🌊 How Shiva Caught the Heavenly River Ganga! #shorts",
        "youtube_tags": ["shiva story for kids", "ganga descent story", "indian devotional kids", "mythology shorts", "sacred stories"],
    },
    {
        "title": "Navratri: The Magical Meaning of Nine Nights of Devi Maa!",
        "hook": "Why is Navratri celebrated for nine whole nights with nine different colors and dances?!",
        "takeaway": "Every day brings a fresh chance to honor strength, knowledge, music, and gratitude!",
        "visual_idea": "Vibrant traditional Navratri lamps and nine glowing lotus petals under festive golden temple arches",
        "youtube_title": "🌺 Why Navratri Honors Devi Maa for Nine Nights! #shorts",
        "youtube_tags": ["navratri story kids", "devi maa nine nights", "indian festival story", "durga puja story", "kids culture"],
    },
    {
        "title": "Young Prahlad & Why True Courage Needs Zero Fear!",
        "hook": "How did one brave little boy stay completely calm even when facing a roaring fiery palace?!",
        "takeaway": "When your heart holds truth and kindness, courage shows up right when you need it most!",
        "visual_idea": "Calm glowing young Prahlad praying peacefully inside a sunlit golden palace courtyard",
        "youtube_title": "🌟 How Brave Little Prahlad Defeated Fear! #shorts",
        "youtube_tags": ["prahlad story for kids", "holi story kids", "indian devotional stories", "moral story kids", "courage"],
    },
    {
        "title": "Parvati Maa & The Secret of the Mountain's Patient Love!",
        "hook": "Did you know Parvati Maa means 'Daughter of the Mountains'—and why patience made her unstoppable?",
        "takeaway": "Standing steady like a mountain helps you achieve even the hardest goals with kindness!",
        "visual_idea": "Peaceful Parvati Maa meditating gracefully among sunlit Himalayan snow peaks and blooming flowers",
        "youtube_title": "🏔️ Why Parvati Maa Is Called Daughter of the Mountains! #shorts",
        "youtube_tags": ["parvati maa story", "devi maa stories", "shiva parvati kids", "himalayas legend", "devotional shorts"],
    },
]

MATH_STARTER_EPISODES: list[dict[str, Any]] = [
    {
        "title": "How 10-Year-Old Gauss Added 1 to 100 in 5 Seconds!",
        "hook": "His teacher gave busywork: add every number from 1 to 100. Little Gauss answered in FIVE seconds!",
        "takeaway": "Pairing 1+100, 2+99, 3+98 gives fifty pairs of 101—and 50 x 101 = 5,050 in one second!",
        "visual_idea": "Glowing number blocks arching into pairs showing 1+100=101 and 50 pairs glowing on chalkboard",
        "youtube_title": "🧮 How a 10-Year-Old Added 1 to 100 in 5 Seconds! #shorts",
        "youtube_tags": ["gauss math trick", "add 1 to 100", "math tricks for kids", "fun math story", "mental math"],
    },
    {
        "title": "The 9-Times Table Finger Trick That Never Fails!",
        "hook": "Forget memorizing! Did you know your own 10 fingers are a secret 9-times table calculator?!",
        "takeaway": "Fold down finger N: fingers on the left are tens, fingers on the right are ones!",
        "visual_idea": "Playful cartoon hands holding up 10 fingers with glowing 3x9=27 highlighted blocks",
        "youtube_title": "🖐️ The 9-Times Table Finger Trick Every Kid Loves! #shorts",
        "youtube_tags": ["9 times table trick", "finger math trick", "multiplication for kids", "easy math", "math shorts"],
    },
    {
        "title": "The Mind-Blowing Paper Fold That Reaches the Moon!",
        "hook": "Wait—how thick would a single sheet of paper be if you could fold it in half 42 times?!",
        "takeaway": "Doubling grows explosively fast: 2 to the power of 42 reaches past the 384,000 km Moon!",
        "visual_idea": "Crisp animated paper fold tower doubling past clouds, airplanes, satellites right up to the Moon",
        "youtube_title": "📄 Fold Paper 42 Times and Reach the MOON?! #shorts",
        "youtube_tags": ["paper fold to the moon", "exponential growth kids", "math amazement", "powers of two", "stem shorts"],
    },
    {
        "title": "Why Bees Always Build Perfect Hexagons (Nature's Math!)",
        "hook": "Why don't honeybees build round or square honeycomb rooms instead of six-sided hexagons?!",
        "takeaway": "Hexagons lock together with zero wasted gaps while using the least wax for maximum honey!",
        "visual_idea": "Side-by-side comparison of circles leaving gaps vs glowing golden hexagons locking tight",
        "youtube_title": "🐝 Why Bees Are Secret Math Geniuses (Hexagons)! #shorts",
        "youtube_tags": ["why bees build hexagons", "honeycomb math", "nature geometry kids", "science and math", "stem kids"],
    },
    {
        "title": "One Grain of Rice Doubled on a Chessboard = Trillions?!",
        "hook": "A wise inventor asked a king for just ONE grain of rice on square one—doubled each chessboard square!",
        "takeaway": "By square 64, doubling reaches over 18 quintillion grains—more rice than the whole kingdom grew!",
        "visual_idea": "Glowing chessboard filling from tiny rice grains on square 1 to an overflowing mountain on square 64",
        "youtube_title": "♟️ The Chessboard Rice Riddle That Tricked a King! #shorts",
        "youtube_tags": ["chessboard rice story", "ancient indian math story", "doubling riddle", "math story kids", "powers of 2"],
    },
    {
        "title": "How One Stick & Shadow Measured the Whole Earth!",
        "hook": "2,200 years ago, Eratosthenes measured Earth's entire size using a wooden stick and noon shadows!",
        "takeaway": "Comparing two shadow angles and the distance between cities gave Earth's circumference within 2%!",
        "visual_idea": "Curved Earth diagram with sunlit vertical sticks casting zero shadow in one city and an angle shadow in another",
        "youtube_title": "🌍 Measuring the Entire Earth With Just One Stick! #shorts",
        "youtube_tags": ["eratosthenes earth circumference", "shadow math kids", "ancient geometry", "fun math history", "stem shorts"],
    },
    {
        "title": "The Magic Fibonacci Spiral Inside Every Sunflower!",
        "hook": "Count the spirals in a pineapple or sunflower—why do the numbers 5, 8, 13, 21 keep appearing?!",
        "takeaway": "Add the last two numbers (1, 1, 2, 3, 5, 8, 13...) and you unlock nature's packing secret!",
        "visual_idea": "Golden Fibonacci spiral squares blooming over a geometric sunflower seed pattern",
        "youtube_title": "🌻 The Secret Math Code Inside Every Sunflower! #shorts",
        "youtube_tags": ["fibonacci sequence kids", "sunflower math", "golden spiral", "math in nature", "tiny genius"],
    },
    {
        "title": "Why Every Triangle Makes Bridges Nearly Unbreakable!",
        "hook": "Push on a square frame and it wobbles flat—push on a triangle and it refuses to budge! Why?",
        "takeaway": "A triangle's three sides lock every angle tight, spreading heavy weight evenly across bridges!",
        "visual_idea": "Animated force arrows showing a square collapsing sideways while a crisp truss triangle stays rock solid",
        "youtube_title": "🔺 Why Bridges Use Triangles Instead of Squares! #shorts",
        "youtube_tags": ["why triangles are strong", "bridge math kids", "geometry in real life", "engineering for kids", "math shorts"],
    },
    {
        "title": "Why Can't You Divide Any Number by Zero?!",
        "hook": "Zero times anything is zero—so why does every calculator scream ERROR when you divide by 0?!",
        "takeaway": "Sharing 10 cookies among 0 friends makes zero sense—no number times 0 can ever equal 10!",
        "visual_idea": "Playful cartoon cookie jars and calculator screen flashing bold glowing equals confusion",
        "youtube_title": "➗ Why Calculators HATE Dividing by Zero! #shorts",
        "youtube_tags": ["why cant divide by zero", "zero math explained", "fun math for kids", "numbers mystery", "stem kids"],
    },
    {
        "title": "The Pizza Slice Trick That Proves What Pi (π) Really Is!",
        "hook": "Wrap any pizza's crust edge three times across the middle—notice that tiny extra 0.14 left over?!",
        "takeaway": "Whether it's a tiny coin or giant Earth, circle edge divided by width ALWAYS equals 3.14159 (Pi)!",
        "visual_idea": "Crisp animated circle unrolling its circumference strip against three diameters plus glowing .14 gap",
        "youtube_title": "🍕 The Pizza Trick That Explains Pi (3.14) Forever! #shorts",
        "youtube_tags": ["what is pi for kids", "pizza pi math", "circle circumference", "easy geometry kids", "tiny genius"],
    },
]

EXTRA_SCIENCE_EPISODES: list[dict[str, Any]] = [
    {
        "title": "Why Lakes Freeze ONLY on Top—Never From the Bottom!",
        "hook": "If cold things sink, why doesn't a lake freeze solid from the bottom up and trap the fish?!",
        "takeaway": "Water gets heaviest at 4°C, while lighter ice floats on top like a cozy blanket protecting fish below!",
        "visual_idea": "Clean cross-section diagram of a winter lake: ice layer on top, pine trees, and fish swimming safely in 4°C water below",
        "youtube_title": "❄️ Why Lakes Never Freeze Solid From the Bottom! #shorts",
        "youtube_tags": ["why lakes freeze on top", "water density kids", "winter science kids", "fish in frozen lake", "science shorts"],
    },
    {
        "title": "How Giant Airplanes Stay Up Without Flapping Wings!",
        "hook": "A heavy passenger jet weighs as much as 50 elephants—so how does smooth air hold it in the sky?!",
        "takeaway": "Curved wings push rushing air downward and create lower pressure above, lifting tons effortlessly!",
        "visual_idea": "Clean cross-section of curved airplane wing with glowing blue airflow streamlines lifting upward",
        "youtube_title": "✈️ How Do Heavy Airplanes Actually Stay in the Sky?! #shorts",
        "youtube_tags": ["how airplanes fly kids", "lift science diagram", "aerodynamics for kids", "physics shorts", "stem kids"],
    },
    {
        "title": "What Happens Inside a Popcorn Kernel Right Before POP?!",
        "hook": "Inside every tiny yellow corn seed hides a microscopic drop of water ready to explode at 180°C!",
        "takeaway": "Trapped steam builds huge pressure inside the hard shell until starch puffs 40 times bigger!",
        "visual_idea": "Animated cross-section inside a heated corn kernel turning trapped blue water droplets into white steam puff",
        "youtube_title": "🍿 The Tiny Explosion Inside Every Popcorn Kernel! #shorts",
        "youtube_tags": ["why popcorn pops science", "kitchen science kids", "steam pressure kids", "fun physics", "tiny genius"],
    },
]

EXTRA_SPACE_EPISODES: list[dict[str, Any]] = [
    {
        "title": "Why Does Mars Glow Rusty Red Like an Old Bicycle?!",
        "hook": "Why is Earth bright blue from space while our neighbor planet Mars looks glowing rusty red?!",
        "takeaway": "Billions of years of iron dust rusting across the whole planet turned Mars into the giant Red Planet!",
        "visual_idea": "Animated comparison diagram of swirling blue Earth next to dusty crimson rusty Mars in space",
        "youtube_title": "🔴 Why Mars Actually Rusted Into the Red Planet! #shorts",
        "youtube_tags": ["why is mars red", "mars facts for kids", "solar system shorts", "space mysteries", "tiny genius"],
    },
    {
        "title": "One Teaspoon of a Neutron Star Weighs as Much as a Mountain!",
        "hook": "Imagine scooping ONE tiny spoonful of a collapsed star—it would weigh heavier than Mount Everest!",
        "takeaway": "A neutron star crushes the mass of a whole sun into a glowing spinning city-sized ball!",
        "visual_idea": "Cutaway diagram comparing a pulsing glowing neutron star the size of a city to a giant mountain on a scale",
        "youtube_title": "⭐ One Spoon of This Star Weighs a Whole Mountain! #shorts",
        "youtube_tags": ["neutron star facts kids", "heaviest thing in space", "space explainer", "astronomy shorts", "tiny genius"],
    },
]


def _make_episode_record(
    *,
    ep_id: int,
    day: int,
    track: dict[str, Any],
    base: dict[str, Any],
    launch_start: dt.date,
    playlist_volume: int = 1,
    playlist_name: str | None = None,
) -> dict[str, Any]:
    sched_date = (launch_start + dt.timedelta(days=day - 1)).isoformat()
    week = ((day - 1) // 7) + 1
    w_start = (launch_start + dt.timedelta(days=(week - 1) * 7)).isoformat()
    w_end = (launch_start + dt.timedelta(days=week * 7 - 1)).isoformat()
    return {
        "episode_id": ep_id,
        "sequence_no": ep_id,
        "day": day,
        "week": week,
        "week_label": f"Week {week} ({w_start} to {w_end})",
        "scheduled_date": sched_date,
        "slot": track["slot"],
        "publish_time_ist": track["publish_time_ist"],
        "series": track["series"],
        "series_key": track["series_key"],
        "playlist_name": playlist_name or track["playlist_name"],
        "playlist_volume": playlist_volume,
        "playlist_order": 0,
        "visual_mode": track["visual_mode"],
        "use_mascot": bool(track["use_mascot"]),
        "title": base["title"],
        "hook": base["hook"],
        "takeaway": base["takeaway"],
        "visual_idea": base["visual_idea"],
        "youtube_title": base.get("youtube_title") or base["title"][:70],
        "youtube_tags": base.get("youtube_tags") or ["tiny genius", "kids education", "shorts"],
        "status": "pending",
        "video_path": None,
        "youtube_url": None,
        "instagram_url": None,
        "facebook_url": None,
        "updated_at": None,
    }


def _recompute_dates_and_orders(state: dict[str, Any]) -> None:
    launch_start = dt.date.fromisoformat(str(state.get("launch_start_date", "2026-12-07")))
    episodes = state.get("episodes", [])
    episodes.sort(key=lambda e: (int(e.get("day", 1)), str(e.get("publish_time_ist", e.get("slot", ""))), int(e["episode_id"])))
    for seq_idx, ep in enumerate(episodes, start=1):
        day = int(ep["day"])
        wk = ((day - 1) // 7) + 1
        w_start = (launch_start + dt.timedelta(days=(wk - 1) * 7)).isoformat()
        w_end = (launch_start + dt.timedelta(days=wk * 7 - 1)).isoformat()
        ep["sequence_no"] = seq_idx
        ep["week"] = wk
        ep["week_label"] = f"Week {wk} ({w_start} to {w_end})"
        ep["scheduled_date"] = (launch_start + dt.timedelta(days=day - 1)).isoformat()

    # Assign playlist_order per playlist_name
    by_pl: dict[str, list[dict[str, Any]]] = {}
    for ep in episodes:
        pname = str(ep.get("playlist_name") or ep.get("series"))
        by_pl.setdefault(pname, []).append(ep)
    for plist in by_pl.values():
        for idx, ep in enumerate(plist, start=1):
            ep["playlist_order"] = idx


def build_playlists_json_from_state(state: dict[str, Any], playlists_path: Path = PLAYLISTS_FILE) -> dict[str, Any]:
    existing_by_name: dict[str, dict[str, Any]] = {}
    if playlists_path.is_file():
        try:
            old = json.loads(playlists_path.read_text(encoding="utf-8"))
            for pl in old.get("playlists", []):
                existing_by_name[str(pl.get("playlist_name", ""))] = pl
        except Exception:
            pass

    groups: dict[str, list[dict[str, Any]]] = {}
    for ep in sorted(state.get("episodes", []), key=lambda e: (int(e.get("sequence_no", 0)), int(e["episode_id"]))):
        pname = str(ep.get("playlist_name") or ep.get("series"))
        groups.setdefault(pname, []).append(ep)

    playlists_out: list[dict[str, Any]] = []
    # Preserve canonical order across SERIES_TRACKS then newer volumes
    ordered_names: list[str] = []
    for tr in SERIES_TRACKS:
        for pname, eps in groups.items():
            if eps[0].get("series_key") == tr["series_key"] and pname not in ordered_names:
                ordered_names.append(pname)
    for pname in groups:
        if pname not in ordered_names:
            ordered_names.append(pname)

    for pname in ordered_names:
        eps = groups[pname]
        first = eps[0]
        skey = str(first.get("series_key") or "general")
        tr = TRACK_BY_KEY.get(skey, {})
        old_pl = existing_by_name.get(pname, {})
        yt_id = old_pl.get("youtube_playlist_id") or next((e.get("youtube_playlist_id") for e in eps if e.get("youtube_playlist_id")), None)
        playlists_out.append(
            {
                "key": f"{skey}_v{first.get('playlist_volume', 1)}",
                "series_key": skey,
                "series": first.get("series", pname),
                "playlist_name": pname,
                "playlist_volume": int(first.get("playlist_volume", 1)),
                "slot": tr.get("slot", first.get("slot", "slot_1_0730")),
                "publish_time_ist": tr.get("publish_time_ist", first.get("publish_time_ist", "07:30")),
                "visual_mode": first.get("visual_mode", tr.get("visual_mode", "storybook_ai")),
                "use_mascot": bool(first.get("use_mascot", tr.get("use_mascot", False))),
                "description": old_pl.get("description") or tr.get("description", ""),
                "privacy": "public",
                "youtube_playlist_id": yt_id,
                "youtube_playlist_url": f"https://www.youtube.com/playlist?list={yt_id}" if yt_id else None,
                "episode_count": len(eps),
                "pending_count": sum(1 for e in eps if e.get("status") == "pending"),
                "uploaded_count": sum(1 for e in eps if bool(e.get("youtube_url"))),
                "episode_ids": [int(e["episode_id"]) for e in eps],
            }
        )

    catalog = {"daily_quota": 6, "playlists": playlists_out}
    playlists_path.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return catalog


def reshape_to_6_daily_playlists(
    episodes_path: Path = EPISODES_FILE,
    playlists_path: Path = PLAYLISTS_FILE,
) -> dict[str, Any]:
    """Reshape episodes catalog into the 6 daily pillars starting Day 2 while preserving Day 1/uploaded URLs."""
    state = json.loads(episodes_path.read_text(encoding="utf-8"))
    launch_start = dt.date.fromisoformat(str(state.get("launch_start_date", "2026-12-07")))
    old_eps = sorted(state.get("episodes", []), key=lambda e: int(e["episode_id"]))
    max_id = max((int(e["episode_id"]) for e in old_eps), default=0)

    # Identify already-live/uploaded episodes to preserve intact (Ep 2, Ep 21, Ep 1)
    preserved: list[dict[str, Any]] = []
    pending_by_old_series: dict[str, list[dict[str, Any]]] = {}
    for ep in old_eps:
        has_live = bool(ep.get("youtube_url") or ep.get("instagram_url") or ep.get("facebook_url"))
        if ep.get("day") == 1 or has_live:
            preserved.append(dict(ep))
        else:
            pending_by_old_series.setdefault(str(ep.get("series", "")), []).append(dict(ep))

    existing_titles = {str(ep.get("title", "")).strip().lower() for ep in old_eps}
    # If re-running reshape cleanly after extra/devotional/math starters already exist, also collect by series_key
    by_skey: dict[str, list[dict[str, Any]]] = {}
    for ep in old_eps:
        has_live = bool(ep.get("youtube_url") or ep.get("instagram_url") or ep.get("facebook_url"))
        if ep.get("day") != 1 and not has_live and ep.get("series_key"):
            by_skey.setdefault(str(ep["series_key"]), []).append(dict(ep))

    new_episodes: list[dict[str, Any]] = []

    # Map preserved Day 1 / already-uploaded episodes into matching reshaped tracks cleanly
    used_day_slots: set[tuple[int, str]] = set()
    for ep in preserved:
        old_ser = str(ep.get("series", ""))
        if "space" in old_ser.lower():
            tr = TRACK_BY_KEY["space_cosmos"]
        elif "science" in old_ser.lower():
            tr = TRACK_BY_KEY["science_mysteries"]
        elif "animal" in old_ser.lower() or "invention" in old_ser.lower():
            tr = TRACK_BY_KEY["animals_inventions"]
        else:
            tr = TRACK_BY_KEY["indian_history_wonders"]

        ep["series"] = tr["series"]
        ep["series_key"] = tr["series_key"]
        ep["playlist_name"] = tr["playlist_name"]
        ep["playlist_volume"] = 1
        ep["visual_mode"] = tr["visual_mode"]
        ep["use_mascot"] = bool(tr["use_mascot"])
        if int(ep.get("day", 1)) >= 2:
            ep["slot"] = tr["slot"]
            ep["publish_time_ist"] = tr["publish_time_ist"]
            used_day_slots.add((int(ep["day"]), tr["slot"]))
        else:
            ep["publish_time_ist"] = "07:30" if ep.get("slot") == "morning" else "16:30"
        new_episodes.append(ep)

    def _assign_track(track: dict[str, Any], items: list[dict[str, Any]], start_day: int = 2) -> None:
        day = start_day
        for item in items:
            while (day, track["slot"]) in used_day_slots:
                day += 1
            used_day_slots.add((day, track["slot"]))
            item["day"] = day
            item["slot"] = track["slot"]
            item["publish_time_ist"] = track["publish_time_ist"]
            item["series"] = track["series"]
            item["series_key"] = track["series_key"]
            item["playlist_name"] = track["playlist_name"]
            item["playlist_volume"] = 1
            item["visual_mode"] = track["visual_mode"]
            item["use_mascot"] = bool(track["use_mascot"])
            new_episodes.append(item)
            day += 1

    # Track 1: Devotional & Devi Maa stories (10 fresh episodes starting Day 2)
    devotional_items = list(by_skey.get("devotional_stories", []))
    for base in DEVOTIONAL_STARTER_EPISODES:
        if base["title"].strip().lower() not in existing_titles:
            max_id += 1
            devotional_items.append(
                _make_episode_record(ep_id=max_id, day=2, track=TRACK_BY_KEY["devotional_stories"], base=base, launch_start=launch_start)
            )
            existing_titles.add(base["title"].strip().lower())
    _assign_track(TRACK_BY_KEY["devotional_stories"], devotional_items, start_day=2)

    # Track 2: Indian History & World Wonders
    hist_items = list(by_skey.get("indian_history_wonders", [])) or (
        pending_by_old_series.get("Series 1: Indian History, Culture & Legends", [])
        + pending_by_old_series.get("Series 6: World Wonders & Ancient Civilizations", [])
    )
    _assign_track(TRACK_BY_KEY["indian_history_wonders"], hist_items, start_day=2)

    # Track 3: Amazing Animals & Cool Inventions
    if by_skey.get("animals_inventions"):
        anim_inv_items = list(by_skey["animals_inventions"])
    else:
        animals = pending_by_old_series.get("Series 3: Amazing Animals & Wild Nature", [])
        inventions = pending_by_old_series.get("Series 4: Cool Inventions & Genius Makers", [])
        anim_inv_items = []
        for i in range(max(len(animals), len(inventions))):
            if i < len(animals):
                anim_inv_items.append(animals[i])
            if i < len(inventions):
                anim_inv_items.append(inventions[i])
    _assign_track(TRACK_BY_KEY["animals_inventions"], anim_inv_items, start_day=2)

    # Track 4: Science & Everyday Mysteries
    sci_items = list(by_skey.get("science_mysteries", []))
    if not sci_items:
        for base in EXTRA_SCIENCE_EPISODES:
            max_id += 1
            sci_items.append(
                _make_episode_record(ep_id=max_id, day=2, track=TRACK_BY_KEY["science_mysteries"], base=base, launch_start=launch_start)
            )
        sci_items.extend(pending_by_old_series.get("Series 5: Human Body & Everyday Science", []))
    _assign_track(TRACK_BY_KEY["science_mysteries"], sci_items, start_day=2)

    # Track 5: Space & Cosmic Adventures (filter out stale duplicate Venus/Jupiter ids if present)
    raw_space = list(by_skey.get("space_cosmos", [])) or list(pending_by_old_series.get("Series 2: Space & Cosmic Adventures", []))
    space_items = [e for e in raw_space if int(e["episode_id"]) not in {74, 75}]
    existing_space_titles = {str(e.get("title", "")).strip().lower() for e in space_items}
    for base in EXTRA_SPACE_EPISODES:
        if base["title"].strip().lower() not in existing_space_titles:
            max_id += 1
            space_items.append(
                _make_episode_record(ep_id=max_id, day=2, track=TRACK_BY_KEY["space_cosmos"], base=base, launch_start=launch_start)
            )
            existing_space_titles.add(base["title"].strip().lower())
    _assign_track(TRACK_BY_KEY["space_cosmos"], space_items, start_day=2)

    # Track 6: Magical Mathematics & Brain Tricks (10 fresh episodes starting Day 2)
    math_items = list(by_skey.get("magical_math", []))
    for base in MATH_STARTER_EPISODES:
        if base["title"].strip().lower() not in existing_titles:
            max_id += 1
            math_items.append(
                _make_episode_record(ep_id=max_id, day=2, track=TRACK_BY_KEY["magical_math"], base=base, launch_start=launch_start)
            )
            existing_titles.add(base["title"].strip().lower())
    _assign_track(TRACK_BY_KEY["magical_math"], math_items, start_day=2)

    state["daily_quota"] = 6
    state["schedule_slots"] = [
        {
            "slot": t["slot"],
            "publish_time_ist": t["publish_time_ist"],
            "series_key": t["series_key"],
            "series": t["series"],
            "visual_mode": t["visual_mode"],
            "use_mascot": t["use_mascot"],
        }
        for t in SERIES_TRACKS
    ]
    state["episodes"] = new_episodes
    _recompute_dates_and_orders(state)
    episodes_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return build_playlists_json_from_state(state, playlists_path=playlists_path)


def _generate_next_volume_with_llm(
    track: dict[str, Any],
    next_vol: int,
    existing_titles: list[str],
    count: int = 10,
) -> tuple[str, str, list[dict[str, Any]]]:
    """Use Groq `openai/gpt-oss-120b` (or Gemini fallback) + Content Brain directives to generate Volume N+1."""
    avoid = "; ".join(existing_titles[-25:])
    brain = load_brain()
    skey = str(track.get("series_key") or "")
    directive = (brain.get("series_directives") or {}).get(skey, {})
    hooks_cfg = brain.get("hook_frameworks") or {}
    pref_hooks = [
        f"{hooks_cfg[hk].get('label', hk)}: {hooks_cfg[hk].get('formula', '')}"
        for hk in (directive.get("hook_preference") or [])
        if hk in hooks_cfg
    ]
    winning_notes = "; ".join(str(p) for p in (brain.get("winning_patterns") or [])[:3])
    banned_notes = ", ".join(str(c) for c in (brain.get("banned_cliches") or []))
    mascot_note = "Mascot ON + diagram focus" if directive.get("use_mascot", track.get("use_mascot")) else "Mascot OFF (pure storybook/scene)"

    prompt = (
        f"You are designing Volume {next_vol} of a viral kids educational YouTube Shorts series (ages 5-11).\n"
        f"Pillar category: {track['series']}\n"
        f"Visual mode: {directive.get('visual_mode', track['visual_mode'])} ({mascot_note})\n"
        f"Series Tone: {directive.get('tone', track.get('description', ''))}\n"
        f"Visual Focus: {directive.get('visual_focus', '')}\n"
        f"Preferred Hooks: {' | '.join(pref_hooks) if pref_hooks else 'Curiosity Gap & Impossible Number'}\n"
        f"Winning Patterns: {winning_notes}\n"
        f"Banned Hook Cliches (NEVER use): {banned_notes}\n"
        f"Avoid repeating these existing titles: {avoid}\n\n"
        f"Generate a fresh playlist volume name, a short 1-sentence YouTube playlist description, and EXACTLY {count} "
        "non-repeating, curiosity-driven, kid-safe Shorts episode ideas.\n"
        "For Devotional series: cover beloved Indian Devi Maa (Durga, Kali, Saraswati, Lakshmi, Parvati) and Hindu epic/god wisdom tales with warmth and reverence.\n"
        "For Math/Science/Space: pick surprising mysteries and visualizable paradoxes like MindKnowledgePower / BeMyWay.\n\n"
        "Return ONLY valid JSON object:\n"
        "{\n"
        f'  "playlist_name": "Tiny Genius: ... (Vol. {next_vol})",\n'
        '  "playlist_description": "...",\n'
        '  "episodes": [\n'
        "    {\n"
        '      "title": "...",\n'
        '      "hook": "Scroll-stopping 1-sentence opening hook",\n'
        '      "takeaway": "Memorable kid-friendly explanation takeaway",\n'
        '      "visual_idea": "Specific vivid visual scene description without text",\n'
        '      "youtube_title": "Emoji + catchy title under 65 chars + #shorts",\n'
        '      "youtube_tags": ["tag1", "tag2", "tag3", "tag4", "tag5"]\n'
        "    }\n"
        "  ]\n"
        "}"
    )
    txt, source = generate_text_best(prompt, max_tokens=4096, temperature=0.8)
    parsed = extract_json_payload(txt)
    if isinstance(parsed, dict) and isinstance(parsed.get("episodes"), list) and len(parsed["episodes"]) >= 3:
        pname = str(parsed.get("playlist_name") or f"{track['playlist_name']} (Vol. {next_vol})").strip()
        pdesc = str(parsed.get("playlist_description") or track["description"]).strip()
        clean_eps: list[dict[str, Any]] = []
        for item in parsed["episodes"][:count]:
            if isinstance(item, dict) and item.get("title") and item.get("hook") and item.get("takeaway"):
                clean_eps.append(item)
        if clean_eps:
            log_event("playlist.llm_generate", status="ok", details={"series_key": track["series_key"], "volume": next_vol, "source": source, "count": len(clean_eps)})
            return pname, pdesc, clean_eps

    # Deterministic safe fallback if API unavailable
    pname = f"{track['playlist_name']} (Vol. {next_vol})"
    fallback_eps = []
    for idx in range(1, count + 1):
        fallback_eps.append(
            {
                "title": f"{track['series'].split(':')[-1].strip()} Mystery #{next_vol}.{idx}",
                "hook": f"Wait—how does this surprising secret about {track['series'].split(':')[-1].strip()} actually work?",
                "takeaway": "Curiosity turns everyday wonders into unforgettable Tiny Genius discoveries!",
                "visual_idea": "Vibrant illustrated educational scene filled with wonder and glowing discovery details",
                "youtube_title": f"✨ {track['series'].split(':')[-1].strip()} Mystery #{next_vol}.{idx} #shorts",
                "youtube_tags": ["tiny genius", "kids education", "learning shorts", track["series_key"]],
            }
        )
    return pname, track["description"], fallback_eps


def check_and_replenish_playlists(
    *,
    min_pending: int = 1,
    batch_size: int = 10,
    target_keys: list[str] | None = None,
    sync_youtube: bool = False,
    dry_run: bool = False,
) -> list[dict[str, Any]]:
    """Independently check each of the 6 playlists; immediately create Vol N+1 for any playlist at <= min_pending."""
    logger = get_logger("playlist_replenisher")
    state = json.loads(EPISODES_FILE.read_text(encoding="utf-8"))
    launch_start = dt.date.fromisoformat(str(state.get("launch_start_date", "2026-12-07")))
    today_day = max(1, (get_ist_now().date() - launch_start).days + 1)
    episodes = state.get("episodes", [])

    created_reports: list[dict[str, Any]] = []
    max_ep_id = max((int(e["episode_id"]) for e in episodes), default=0)

    for tr in SERIES_TRACKS:
        skey = tr["series_key"]
        if target_keys and skey not in target_keys:
            continue
        track_eps = [e for e in episodes if e.get("series_key") == skey]
        pending_eps = [e for e in track_eps if e.get("status") == "pending"]
        if len(pending_eps) > min_pending:
            continue

        cur_vol = max((int(e.get("playlist_volume", 1)) for e in track_eps), default=1)
        next_vol = cur_vol + 1
        last_day = max((int(e.get("day", 1)) for e in track_eps), default=today_day)
        next_start_day = max(today_day + 1, last_day + 1)
        existing_titles = [str(e.get("title", "")) for e in track_eps]

        if dry_run:
            created_reports.append(
                {
                    "series_key": skey,
                    "dry_run": True,
                    "pending_remaining": len(pending_eps),
                    "would_create_volume": next_vol,
                    "would_start_day": next_start_day,
                }
            )
            continue

        pname, pdesc, generated_list = _generate_next_volume_with_llm(tr, next_vol, existing_titles, count=batch_size)
        for offset, base in enumerate(generated_list):
            max_ep_id += 1
            rec = _make_episode_record(
                ep_id=max_ep_id,
                day=next_start_day + offset,
                track=tr,
                base=base,
                launch_start=launch_start,
                playlist_volume=next_vol,
                playlist_name=pname,
            )
            episodes.append(rec)

        report = {
            "series_key": skey,
            "playlist_name": pname,
            "volume": next_vol,
            "episodes_added": len(generated_list),
            "start_day": next_start_day,
        }
        created_reports.append(report)
        logger.info("Replenished %s -> %s (%s eps from Day %s)", skey, pname, len(generated_list), next_start_day)

    if created_reports and not dry_run:
        _recompute_dates_and_orders(state)
        EPISODES_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        cat = build_playlists_json_from_state(state, playlists_path=PLAYLISTS_FILE)
        try:
            from tinygenius.uploaders.supabase_store import can_write, upsert_episodes, upsert_playlists

            if can_write():
                upsert_playlists(cat.get("playlists", []))
                upsert_episodes(state.get("episodes", []))
        except Exception:
            pass
        if sync_youtube:
            try:
                from tinygenius.uploaders.youtube_playlist_manager import sync_all_playlists

                sync_all_playlists()
            except Exception as exc:
                logger.warning("YouTube playlist sync after replenish skipped: %s", exc)

    return created_reports


def main() -> None:
    parser = argparse.ArgumentParser(description="Tiny Genius 6-playlist shaper & independent LLM auto-replenisher.")
    parser.add_argument("--reshape", action="store_true", help="Reshape catalog into the 6 daily playlists (Devotional + Math included)")
    parser.add_argument("--replenish", action="store_true", help="Check each playlist independently and generate Vol N+1 if low")
    parser.add_argument("--series-key", type=str, default=None, help="Optionally check/replenish only one series_key")
    parser.add_argument("--min-pending", type=int, default=1, help="Trigger threshold for pending episodes in a playlist")
    parser.add_argument("--dry-run", action="store_true", help="Preview replenishment without modifying files")
    args = parser.parse_args()

    if args.reshape:
        cat = reshape_to_6_daily_playlists()
        print(json.dumps({"reshaped_playlists": [(p["slot"], p["playlist_name"], p["episode_count"], p["use_mascot"]) for p in cat["playlists"]]}, indent=2))
        return

    if args.replenish:
        keys = [args.series_key] if args.series_key else None
        res = check_and_replenish_playlists(min_pending=args.min_pending, target_keys=keys, dry_run=args.dry_run)
        print(json.dumps({"replenished": res}, indent=2))
        return

    parser.print_help()


if __name__ == "__main__":
    main()
