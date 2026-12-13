# Little Wonder Makers: Kids Educational Shorts & Reels Content Catalog (original 60-episode idea bank)

> **Current operating model (supersedes the numbers below):** 6 uploads/day (07:30, 10:30, 13:30, 16:30, 19:00, 21:00 IST), 24-32 second videos (28-32s target, 68-86 spoken words, 9-13 words/scene), a live catalog of 85+ episodes in `tinygenius/data/episodes_status.json` that is auto-topped-up, and a fixed daily mix of 1 tech + 1 god-information + 4 free (LLM-chosen) episodes. Titles carry no literal `#shorts` (the hashtag lives in the description). This file is kept as the original idea bank for reference.

> **Target Audience:** Curious kids ages **4–10** (and parents/educators who save and share wholesome, screen-smart learning videos)  
> **Upload Cadence:** **6 Videos / Day** (42 videos/week; the original 60-episode launch bank below was the 2/day plan and is now auto-extended)  
> **Platforms:** **YouTube Shorts** & **Instagram Reels** (9:16 vertical · 24–32 seconds · AI-generated visuals + warm storybook narration)

---

## 1. Channel Strategy for 2x/Day Uploads (YouTube Shorts & Instagram Reels)

### 1.1 The Dual-Slot Daily Programming Model
Uploading twice daily builds fast algorithmic momentum without fatiguing young viewers when each slot serves a distinct curiosity lane:

| Daily Slot | Ideal Publish Window (IST / EST) | Core Pillar | Series Included | Why It Works |
| :--- | :--- | :--- | :--- | :--- |
| **Slot 1 (Morning)** | **7:30 AM – 9:00 AM** (before school / breakfast) | **History, Heritage & World Wonders** | Series 1: *Indian History, Culture & Legends* (20 eps)<br>Series 6: *World Wonders & Ancient Civilizations* (10 eps) | Parents love calm, meaningful morning stories; strong cultural pride drives saves and family WhatsApp/IG shares. |
| **Slot 2 (Afternoon/Evening)** | **4:30 PM – 6:30 PM** (after school / winding down) | **STEM, Space, Nature & Inventions** | Series 2: *Space & Cosmic Adventures* (8 eps)<br>Series 3: *Amazing Animals & Wild Nature* (8 eps)<br>Series 4: *Cool Inventions & Genius Makers* (7 eps)<br>Series 5: *Human Body & Everyday Science* (7 eps) | High visual spectacle (planets, glowing bodies, cute animals, wacky inventions) sparks after-school wonder and repeat watches. |

### 1.2 Platform Optimization: YouTube Shorts vs. Instagram Reels

| Dimension | YouTube Shorts Strategy | Instagram Reels Strategy |
| :--- | :--- | :--- |
| **Discovery Mechanism** | Algorithm tests swipe-away rate in the first **3 seconds** and average percentage viewed (**90–105%+** via seamless loops). | Driven by **Sends/DM Shares**, **Saves** (parents bookmarking for kids), and **3-second watch holds**. |
| **Audience & Compliance** | Set `selfDeclaredMadeForKids=False` (**"No, it's not made for kids"**) for family/parent-co-viewed educational Shorts so **comments stay enabled** and community engagement works. | Parents control the feed! Write captions that address parents (*"Save this 45-sec bedtime fact about Zero!"*) and invite comment answers (*"Which animal fact surprised your kid?"*). |
| **Duration Sweet Spot** | **38–48 seconds** (~90–115 spoken words). Short enough for 100%+ retention; long enough to tell a complete mini-story. | **35–45 seconds** with a punchy curiosity loop at the end (*"Wait—did you notice the secret clue in Scene 1?"*). |
| **Aspect Ratio & Safe Zones** | **1080×1920 (9:16)**. Keep burned-in subtitles in the **middle-lower safe zone** (Y: 1150–1520 px) above the title/channel bar and left of the like/share column. | **1080×1920 (9:16)**. Leave bottom **22%** and right **15%** free of key faces/text; set a bright custom **4:5 / 1:1 grid cover image** with a 3-word bold title. |
| **Audio & Subtitles** | Crisp, expressive storyteller voiceover + gentle marimba/flute/adventure underscore at **-18 to -22 dB** under voice + large, high-contrast **2–4 word kinetic subtitles** (helps early readers!). | Same clean voiceover + trending/original soft instrumental audio. **Never upload a TikTok/YouTube-watermarked file**—export clean master `.mp4` from your pipeline and upload natively to each platform. |
| **End-of-Video Loop / CTA** | Avoid "Subscribe!" begging. Use a **curiosity question** (*"Would YOU ride a stone chariot? Tell someone at dinner!"*) or loop back into the opening line. | End with an interactive question for parent-child chat, paired with a caption CTA: *"Save for curious little minds & share with a parent!"* |

### 1.3 Sustainable 2x/Day Weekly Batch Workflow
Production is automated at 6 shorts/day (script batches of 12 every 2 days). The original manual 2/day batching blocks were:
1. **Sunday (90 min) — Script & Prompt Batch:** Pick 14 episodes from the calendar, run the Voiceover Script Prompt (Section 3.2) for all 14, and generate 6–7 image prompts per episode (~90 images queued).
2. **Monday & Thursday Evenings (60 min each) — AI Voice & Visual Render:** Generate TTS voiceovers (`edge-tts` / ElevenLabs), render 9:16 illustrations, and run an automated FFmpeg/MoviePy script for Ken Burns motion, kinetic subtitles, SFX chimes, and soft music.
3. **Daily (10 min) — Schedule & Cross-Post:** Upload native clean `.mp4` masters to YouTube Studio (scheduled 7–14 days ahead) and Instagram/Meta Business Suite.

---

## 2. The 60-Episode Content Catalog (6 Themed Series)

> **Summary Breakdown (60 Total Episodes):**  
> - **Series 1 — Indian History, Culture & Legends:** 20 episodes (Ep 1–20)  
> - **Series 2 — Space & Cosmic Adventures:** 8 episodes (Ep 21–28)  
> - **Series 3 — Amazing Animals & Wild Nature:** 8 episodes (Ep 29–36)  
> - **Series 4 — Cool Inventions & Genius Makers:** 7 episodes (Ep 37–43)  
> - **Series 5 — Human Body & Everyday Science:** 7 episodes (Ep 44–50)  
> - **Series 6 — World Wonders & Ancient Civilizations:** 10 episodes (Ep 51–60)  

---

### Series 1: Indian History, Culture & Legends (20 Episodes)

#### Ep 1. The 5,000-Year-Old Toy City of Harappa (Indus Valley)
- **3-Second Hook:** *"What if kids 5,000 years ago played with little clay carts just like your toy trucks?!"*
- **Core Kid-Friendly Takeaway:** The ancient Indus Valley cities of Harappa and Mohenjo-daro had neat grid streets, indoor bathrooms, covered drains, and adorable terracotta toy carts with spinning wheels.
- **AI Visual Style / Scene Idea:** 3D Pixar-style animated sun-baked brick city at golden hour, showing a smiling ancient kid pulling a miniature terracotta bull-cart down a clean brick lane past tidy two-story houses.

#### Ep 2. How Ancient India Gave the World ZERO! (Aryabhata & Brahmagupta)
- **3-Second Hook:** *"Before ancient India, how could you write '100' if nobody had invented the number ZERO?!"*
- **Core Kid-Friendly Takeaway:** Ancient Indian mathematician Aryabhata used a brilliant place-value system, and Brahmagupta wrote the rules for zero (*shunya*), turning "nothing" into the superpower behind counting, rockets, and computers.
- **AI Visual Style / Scene Idea:** Magical glowing starry observatory in ancient India; a friendly bearded scholar draws a radiant golden circle `0` in glowing sand as glowing numbers 10, 100, and tiny stars pop into the night sky.

#### Ep 3. The Warrior King Who Chose Kindness (Emperor Ashoka)
- **3-Second Hook:** *"Why did a mighty emperor throw down his sword and start planting trees instead?"*
- **Core Kid-Friendly Takeaway:** After seeing how much pain war caused, Emperor Ashoka chose peace and kindness—carving helpful rules on stone pillars, planting shade trees, and building rest stops for travelers and animals.
- **AI Visual Style / Scene Idea:** Warm storybook 3D animation of a grand ancient Indian emperor gently placing his crown beside a carved sandstone Ashoka Pillar topped with four majestic lions while deer rest under newly planted mango trees.

#### Ep 4. The Queen Who Leaped on Horseback! (Rani Lakshmibai)
- **3-Second Hook:** *"Can you imagine riding a horse so fast you leap straight off a giant stone fort?!"*
- **Core Kid-Friendly Takeaway:** Young Manu grew up reading books and mastering horse riding, becoming Rani Lakshmibai of Jhansi—a fearless queen who protected her people with courage and quick thinking.
- **AI Visual Style / Scene Idea:** Heroic, kid-friendly 3D animated scene of a determined queen in bright royal red-and-gold attire soaring on a noble white horse over sunlit ramparts with billowing clouds and zero scary imagery.

#### Ep 5. The Giant Stone Chariot That Tells Time! (Konark Sun Temple)
- **3-Second Hook:** *"This ancient Indian temple looks like a giant chariot—and its stone wheels are actually giant clocks!"*
- **Core Kid-Friendly Takeaway:** Built 750+ years ago in Odisha, the Konark Sun Temple has 24 intricately carved stone wheels pulled by 7 stone horses; sunlight hits the wheel spokes to work as real sundials.
- **AI Visual Style / Scene Idea:** Sweeping 9:16 sunlit 3D view of a towering carved sandstone temple wheel; a cheerful firefly mascot traces the shadow moving across the spokes like a glowing clock hand.

#### Ep 6. The Ancient Mega-Library of Nalanda
- **3-Second Hook:** *"Picture a library nine stories tall filled with thousands of palm-leaf books—1,500 years ago!"*
- **Core Kid-Friendly Takeaway:** Nalanda University in ancient Bihar welcomed students from all across Asia to study math, medicine, stars, and stories, proving sharing knowledge connects the whole world.
- **AI Visual Style / Scene Idea:** Lush red-brick courtyard of ancient Nalanda filled with glowing oil lamps, smiling young scholars walking across stone bridges, and towering shelves of neatly tied palm-leaf manuscripts.

#### Ep 7. Chanakya: The Clever Teacher Who Built an Empire
- **3-Second Hook:** *"How did one quiet teacher with zero army outsmart a giant kingdom using only his brain?"*
- **Core Kid-Friendly Takeaway:** Wise teacher Chanakya mentored young Chandragupta Maurya and showed that good planning, fairness, and teamwork are stronger than loud boasting.
- **AI Visual Style / Scene Idea:** Cozy candlelit study at ancient Takshashila; a sharp-eyed teacher in simple robes moves carved wooden game pieces across a map while a young student watches with wide eyes.

#### Ep 8. Panchatantra: The Clever Bunny & the Grumpy Lion
- **3-Second Hook:** *"How could a tiny fluffy rabbit defeat the scariest lion in the jungle without fighting?"*
- **Core Kid-Friendly Takeaway:** In this classic Indian Panchatantra fable, a smart rabbit tricks a greedy lion into roaring at his own reflection in a deep well, teaching kids that brains beat bullying.
- **AI Visual Style / Scene Idea:** Expressive 3D storybook forest; a cute wide-eared bunny points nervously into a mossy stone well while a cartoonish puffy-maned lion peeks in and gets startled by his own rippling reflection.

#### Ep 9. Panchatantra: The Monkey Who Left His Heart on a Tree!
- **3-Second Hook:** *"Wait—did a clever monkey really trick a crocodile by saying he forgot his heart at home?!"*
- **Core Kid-Friendly Takeaway:** When a crocodile tried to betray his monkey friend, the quick-thinking monkey stayed calm and joked his heart was hanging on the berry tree—showing how staying calm helps you solve tricky problems.
- **AI Visual Style / Scene Idea:** Vibrant tropical river; a playful cinnamon-colored monkey rides on the back of a goofy green crocodile before leaping safely up into a tree full of glowing purple jamun berries.

#### Ep 10. The Iron Pillar That Never Rusts! (Delhi)
- **3-Second Hook:** *"Why hasn't this 1,600-year-old metal pillar turned rusty even after a thousand monsoon rains?"*
- **Core Kid-Friendly Takeaway:** Ancient Indian metalworkers crafted Delhi's Iron Pillar with a special mix of iron and phosphorus that forms an invisible protective shield against rust.
- **AI Visual Style / Scene Idea:** Time-lapse storybook animation of monsoon raindrops, snow, and sunshine bouncing off a tall gleaming dark-metal pillar like tiny sparkling bubbles off an invisible umbrella.

#### Ep 11. The Upside-Down Water Palace! (Rani ki Vav Stepwell)
- **3-Second Hook:** *"Why did an ancient Indian queen build a seven-story palace going DOWN into the ground?!"*
- **Core Kid-Friendly Takeaway:** Rani ki Vav in Gujarat is an underground stepwell carved with hundreds of sculptures to catch and keep cool, clean water safe in a hot, dry land.
- **AI Visual Style / Scene Idea:** Vertical 9:16 downward camera pan through dramatic sunlit carved sandstone steps descending seven levels to a shimmering turquoise pool at the bottom.

#### Ep 12. The Temple Carved From ONE Single Mountain! (Kailasa at Ellora)
- **3-Second Hook:** *"They didn't stack a single brick to build this temple—they carved it DOWNWARD out of one giant rock!"*
- **Core Kid-Friendly Takeaway:** Builders at Ellora Caves sculpted the entire multi-story Kailasa Temple from top to bottom out of a single basalt cliff, proving patience and imagination can reshape mountains.
- **AI Visual Style / Scene Idea:** Magical miniature chisel animation carving downward into a massive dark cliff face, revealing stone elephants, bridges, and spires emerging cleanly from solid rock.

#### Ep 13. The Living Bridges That Grow Stronger Every Year! (Meghalaya)
- **3-Second Hook:** *"Most wooden bridges rot in the rain—so how do these Indian bridges GROW stronger instead?!"*
- **Core Kid-Friendly Takeaway:** In rainy Meghalaya, Khasi and Jaintia communities gently guide living rubber-tree roots across rivers so the bridges weave themselves stronger for hundreds of years.
- **AI Visual Style / Scene Idea:** Misty emerald rainforest waterfall; glowing green tree roots curl in fast-motion across a rushing turquoise stream as kids walk safely across the living root bridge.

#### Ep 14. How Ancient India Invented Chess! (Chaturanga)
- **3-Second Hook:** *"Did you know the game of chess started in India with elephants and chariots instead of queens?!"*
- **Core Kid-Friendly Takeaway:** Called *Chaturanga* ("four divisions of the army"), this 1,400-year-old Indian board game traveled the world and became modern chess, training patience and strategy.
- **AI Visual Style / Scene Idea:** Close-up 3D wooden game board where adorable carved ivory/wood elephants, horses, and foot soldiers come to life, hop across squares, and morph into modern chess pieces.

#### Ep 15. The Musical Stone Pillars of Hampi
- **3-Second Hook:** *"What happens when you gently tap these solid granite temple pillars in South India?"*
- **Core Kid-Friendly Takeaway:** Ancient stone-carvers in Hampi shaped hollow-sounding granite pillars at the Vittala Temple so each column rings out a different musical note like a stone xylophone!
- **AI Visual Style / Scene Idea:** Golden-hour temple pavilion; a curious kid lightly taps slender carved stone pillars with a wooden stick, sending colorful floating musical notes (`Sa, Re, Ga, Ma`) drifting into the air.

#### Ep 16. The Giant Stone Clock of Jaipur! (Jantar Mantar)
- **3-Second Hook:** *"How big does a sundial need to be to tell time to just TWO seconds?!"*
- **Core Kid-Friendly Takeaway:** Maharaja Jai Singh II built Jantar Mantar in Jaipur with towering geometric stone instruments—including Samrat Yantra, a giant sundial as tall as an eight-story building.
- **AI Visual Style / Scene Idea:** Bright pink-and-cream Jaipur courtyard; a colossal triangular stone ramp casts a crisp moving shadow across curved marble dials while tiny kids marvel from below.

#### Ep 17. Chhatrapati Shivaji's Unsinkable Sea Fort! (Sindhudurg)
- **3-Second Hook:** *"How do you build a giant stone castle right in the middle of crashing ocean waves?!"*
- **Core Kid-Friendly Takeaway:** Chhatrapati Shivaji Maharaj used clever engineering—pouring molten lead and limestone mortar into interlocking rocks—to build sea forts like Sindhudurg that still stand against Arabian Sea waves.
- **AI Visual Style / Scene Idea:** Dynamic 3D coastal waves splashing harmlessly against a mighty curved stone fortress rising out of bright blue water under a bright orange flag.

#### Ep 18. Tansen: The Musician Who Sang for Rain & Dawn!
- **3-Second Hook:** *"Legends say this Indian singer's music was so magical it felt like sunshine and monsoon rain!"*
- **Core Kid-Friendly Takeaway:** Tansen, one of Emperor Akbar's Nine Gems, mastered classical Indian *ragas*—special musical scales matching morning light, evening calm, and joyful rain.
- **AI Visual Style / Scene Idea:** Palace courtyard at twilight; as a joyful musician plays a glowing tanpura, swirling golden and sapphire sound ribbons turn into gentle raindrops and blooming lotus flowers.

#### Ep 19. Sushruta: The Ancient Doctor Who Studied Lotus Leaves!
- **3-Second Hook:** *"How did an ancient Indian doctor invent clever medical tools over 2,000 years ago?"*
- **Core Kid-Friendly Takeaway:** Sushruta wrote one of the earliest books on surgery and careful healing—even practicing gentle stitching skills on melons and lotus stems before helping real patients!
- **AI Visual Style / Scene Idea:** Bright, cheerful ancient botanical garden; a kind healer inspects neat tiny leaf-like metal tools beside a lotus flower and a pumpkin practice model (zero graphic imagery).

#### Ep 20. Why Sir C.V. Raman Stared at the Blue Sea!
- **3-Second Hook:** *"One boat ride across a bright blue ocean led an Indian scientist to win the Nobel Prize!"*
- **Core Kid-Friendly Takeaway:** In 1921, Sir C.V. Raman wondered why the sea looked even bluer than the sky, leading to his discovery of how light scatters—proving a curious question can change science forever.
- **AI Visual Style / Scene Idea:** Sunny ship deck on sparkling sapphire water; an enthusiastic scientist holds a glass prism as sunlight splits into dancing rainbow beams bouncing off water molecules.

---

### Series 2: Space & Cosmic Adventures (8 Episodes)

#### Ep 21. Why Doesn't the Moon Fall on Our Heads?!
- **3-Second Hook:** *"If gravity pulls everything down, why hasn't the giant Moon crashed onto Earth yet?"*
- **Core Kid-Friendly Takeaway:** The Moon *is* falling toward Earth, but it zooms sideways so fast that it keeps missing us—making a smooth circular orbit around our planet!
- **AI Visual Style / Scene Idea:** Cute 3D animated space scene where a smiling Moon wearing tiny rocket sneakers zooms sideways around a cheerful spinning Earth, leaving a glowing dotted orbit trail.

#### Ep 22. What If You Tried to Stand on Jupiter?
- **3-Second Hook:** *"Bring your spaceship to Jupiter—wait, where is the ground to land on?!"*
- **Core Kid-Friendly Takeaway:** Jupiter is a "gas giant" made mostly of swirling hydrogen and helium clouds with no solid surface—and its Great Red Spot is a storm bigger than Earth!
- **AI Visual Style / Scene Idea:** Cartoon astronaut kid stepping off a little yellow spacecraft onto fluffy swirling orange-and-cream Jupiter clouds, gently bouncing like on giant cotton candy.

#### Ep 23. How Chandrayaan-3 Landed Near the Moon's Secret South Pole!
- **3-Second Hook:** *"Why did India send a tiny space rover to the coldest, darkest side of the Moon?"*
- **Core Kid-Friendly Takeaway:** India's Chandrayaan-3 landed safely near the Moon's South Pole, where deep shadowed craters may hide frozen water ice for future astronauts!
- **AI Visual Style / Scene Idea:** Adorable 3D golden Vikram lander opening its ramp on dusty grey lunar hills while tiny six-wheeled Pragyan rover rolls out with solar wings sparkling in low sunlight.

#### Ep 24. Why Do Stars Twinkle (When Planets Don't)?
- **3-Second Hook:** *"Look up tonight—why do stars blink like fairy lights while planets shine steady?"*
- **Core Kid-Friendly Takeaway:** Stars are so far away their light arrives as a tiny pinpoint, which gets wobbled by Earth's moving air—while closer planets send wider light beams that look steady.
- **AI Visual Style / Scene Idea:** Kid peeking through a cozy bedroom window telescope; wavy blue ribbons of Earth's air wiggle a distant star's thin light beam while a plump Saturn beam stays calm.

#### Ep 25. Saturn's Giant Rings Are Made of Space Snowballs!
- **3-Second Hook:** *"From far away Saturn's rings look like shiny hula hoops—but zoom in and they're icy snowballs!"*
- **Core Kid-Friendly Takeaway:** Saturn's gorgeous rings aren't solid—they are billions of floating chunks of ice, frost, and rock ranging from tiny sand grains to house-sized boulders.
- **AI Visual Style / Scene Idea:** Swooping 9:16 fly-through between glittering floating ice crystals and mini snowballs orbiting a golden striped Saturn.

#### Ep 26. A Day on Venus Is Longer Than Its Whole Year!
- **3-Second Hook:** *"Imagine if your birthday came BEFORE bedtime on the planet next door!"*
- **Core Kid-Friendly Takeaway:** Venus spins backward super slowly—taking 243 Earth days to spin once, while orbiting the Sun in 225 Earth days—so a Venus day is longer than a Venus year!
- **AI Visual Style / Scene Idea:** Silly sleepy cartoon Venus spinning backward in slow motion like a sluggish top while zipping happily around a smiling Sun wearing sunglasses.

#### Ep 27. What Really Happens Inside a Black Hole? (Kid-Safe Edition)
- **3-Second Hook:** *"What's in space that's so super-sticky with gravity that not even a flashlight beam can escape?"*
- **Core Kid-Friendly Takeaway:** A black hole isn't a vacuum cleaner sucking up the universe—it's an ultra-heavy crushed star with super-strong gravity close up, where even light bends right back inside.
- **AI Visual Style / Scene Idea:** Swirling glowing purple-and-gold cosmic whirlpool; harmless little yellow light-fireflies curve around the glowing edge like marbles spinning around a funnel.

#### Ep 28. You Are Literally Made of Stardust!
- **3-Second Hook:** *"Hold up your hand—did you know the stuff inside your bones was cooked inside ancient stars?!"*
- **Core Kid-Friendly Takeaway:** Giant stars long ago forged elements like carbon, calcium, and iron before bursting into space clouds that later formed our Sun, Earth, and every living thing!
- **AI Visual Style / Scene Idea:** Magical shimmering nebula bursting into colorful stardust sparkles that swirl down onto Earth, forming a glowing golden apple and a smiling kid's hand.

---

### Series 3: Amazing Animals & Wild Nature (8 Episodes)

#### Ep 29. Why Do Octopuses Have THREE Hearts and Blue Blood?!
- **3-Second Hook:** *"Can you imagine having THREE beating hearts and bright blue blood—plus nine brains?!"*
- **Core Kid-Friendly Takeaway:** An octopus uses two hearts to pump blood to its gills and one for its body, uses copper-based blue blood to breathe in cold deep water, and has mini-brains in each arm!
- **AI Visual Style / Scene Idea:** Vibrant underwater coral reef; a cute expressive orange octopus holds up glowing heart bubbles while each wiggly tentacle solves a different puzzle jar.

#### Ep 30. How Do Bees Talk by Dancing? (The Waggle Dance!)
- **3-Second Hook:** *"Bees don't talk with words—they tell their friends where yummy flowers are by doing a booty-wiggle dance!"*
- **Core Kid-Friendly Takeaway:** Honeybees perform a figure-eight "waggle dance" inside the hive; the dance angle tells sisters which direction to fly relative to the Sun, and the waggle time tells how far!
- **AI Visual Style / Scene Idea:** Sunny honeycomb stage inside a golden hive; a fuzzy little bee wearing tiny dance shoes does a figure-eight wiggle while cheering bee friends follow a glowing flower map.

#### Ep 31. Meet the Tiny Shrimp With a Punch Faster Than a Rocket! (Mantis Shrimp)
- **3-Second Hook:** *"This colorful sea shrimp is smaller than a banana—yet its punch boils the water around it!"*
- **Core Kid-Friendly Takeaway:** The peacock mantis shrimp stores energy in spring-loaded arms like a mini bow-and-arrow, snapping them so fast it creates tiny glowing bubbles to crack clam shells.
- **AI Visual Style / Scene Idea:** Neon rainbow-colored cartoon mantis shrimp wearing tiny boxing gloves, winding up a spring-coil arm and popping a sparkly underwater bubble next to an amazed crab.

#### Ep 32. Why Do Cats Always Land on Their Feet?
- **3-Second Hook:** *"How does a clumsy-looking kitty flip upside down in mid-air like a tiny ninja?!"*
- **Core Kid-Friendly Takeaway:** Cats have a super-flexible spine and inner-ear balance compass ("righting reflex") that lets them twist their front half first, then their back half, to land paws-down safely.
- **AI Visual Style / Scene Idea:** Slow-motion 3D living room; a fluffy ginger kitten gently tumbles off a soft sofa cushion, spins gracefully in mid-air with glowing balance arrows, and lands on a plush pillow.

#### Ep 33. How Trees Secretly Chat Underground! (The Wood Wide Web)
- **3-Second Hook:** *"Did you know tall forest trees share snacks and warning messages through an underground internet?!"*
- **Core Kid-Friendly Takeaway:** Underground mushroom threads (*mycorrhizae*) connect tree roots together so big "mother trees" can pass extra sugar and water to baby saplings growing in the shade.
- **AI Visual Style / Scene Idea:** Split-screen forest: lush sunlit canopy above, and glowing bioluminescent root-and-mushroom fiber cables passing golden sugar droplets underground to a tiny seedling.

#### Ep 34. Why Don't Penguins' Feet Freeze on Antarctic Ice?!
- **3-Second Hook:** *"You wear thick boots in winter—so why don't penguins turn into ice cubes standing barefoot on snow?!"*
- **Core Kid-Friendly Takeaway:** Penguins have warm-cool blood-vessel heat exchangers in their legs that keep their feet just warm enough not to freeze without wasting body heat!
- **AI Visual Style / Scene Idea:** Adorable chubby baby emperor penguin tapping its tiny flippers on sparkling blue ice; an X-ray glow shows warm red and cool blue ribbons swirling side by side in its legs.

#### Ep 35. The Gecko's Sticky-Free Superpower Feet!
- **3-Second Hook:** *"How can a tiny gecko sprint upside down on slippery glass without using a single drop of glue?!"*
- **Core Kid-Friendly Takeaway:** Gecko toes are covered in millions of microscopic hairs that create tiny electrical cling forces (*van der Waals* forces), letting them stick and unstick effortlessly.
- **AI Visual Style / Scene Idea:** Bright neon-green gecko smiling upside down on a window; dramatic microscope zoom shows tiny tree-like toe hairs gripping invisible bumpy glass molecules.

#### Ep 36. Why Do Elephants Flapping Their Ears Keep Cool?
- **3-Second Hook:** *"An elephant's giant ears aren't just for listening—they're built-in natural air conditioners!"*
- **Core Kid-Friendly Takeaway:** Indian and African elephants pump warm blood through thin blood vessels in their big ears; flapping them cools the blood like a radiator before it returns to the body.
- **AI Visual Style / Scene Idea:** Joyful baby Asian elephant splashing in a sunlit river, flapping wide ears with gentle breezy cooling wind swirls turning warm orange lines into cool sky-blue lines.

---

### Series 4: Cool Inventions & Genius Makers (7 Episodes)

#### Ep 37. How Burrs on a Dog's Fur Invented Velcro!
- **3-Second Hook:** *"One grumpy walk pulling prickly plant burrs off a dog's coat led to the invention on your sneakers!"*
- **Core Kid-Friendly Takeaway:** In 1941, Swiss engineer George de Mestral zoomed in on sticky burrs under a microscope, saw tiny hooks grabbing fur loops, and copied nature to invent Velcro!
- **AI Visual Style / Scene Idea:** Cheerful hiker and shaggy golden dog in a meadow; a microscope bubble zooms into tiny J-shaped plant hooks latching onto fuzzy wool loops, morphing into colorful kid sneaker straps.

#### Ep 38. How an 11-Year-Old Kid Invented the Popsicle by Accident!
- **3-Second Hook:** *"What happens when an 11-year-old leaves his sugary drink outside on a freezing winter night?"*
- **Core Kid-Friendly Takeaway:** In 1905, young Frank Epperson accidentally left fruit soda and a wooden stirring stick on his porch overnight—creating the very first frozen ice pop by morning!
- **AI Visual Style / Scene Idea:** Cozy snowy 1900s porch; a curious boy in a wool scarf pulls a sparkling frozen berry-red pop straight out of a frosted cup and takes a delighted lick.

#### Ep 39. How Do Airplanes Stay Up If They Weigh Tons?!
- **3-Second Hook:** *"If a jumbo jet weighs as much as 60 elephants, how doesn't it plop straight out of the sky?!"*
- **Core Kid-Friendly Takeaway:** Curved airplane wings push moving air downward and speed air over the top, creating an upward push called **lift** that holds the whole plane in the sky!
- **AI Visual Style / Scene Idea:** Bright blue sky with puffy clouds; a smiling passenger jet glides past glowing colorful airflow ribbons swirling faster over its curved wing, lifting it smoothly upward.

#### Ep 40. Why Do Helicopters Need That Little Tail Spinner?!
- **3-Second Hook:** *"Wait—if the big top blade lifts the helicopter, why doesn't the whole helicopter spin like a crazy top?!"*
- **Core Kid-Friendly Takeaway:** Every spin pushes the body the opposite way (Newton's third law!), so the small tail rotor pushes sideways to stop the helicopter from spinning in circles.
- **AI Visual Style / Scene Idea:** Playful red rescue helicopter hovering in the sky; a funny dotted arrow shows it trying to spin like a fidget spinner until the little tail rotor pops out and steadies it!

#### Ep 41. How Traffic Lights Learned to Think! (Garrett Morgan)
- **3-Second Hook:** *"Before three-color traffic lights, cars and horse buggies crashed at crossroads—until one inventor added YELLOW!"*
- **Core Kid-Friendly Takeaway:** Inventor Garrett Morgan created an early three-position traffic signal with a "caution/slow down" warning phase so drivers had time to stop safely before crossing.
- **AI Visual Style / Scene Idea:** Bustling retro cartoon street corner; old-fashioned cars and horses politely pause as a glowing yellow warning light turns on before switching smoothly to red and green.

#### Ep 42. How Does a Magnet Know Which Way Is North?!
- **3-Second Hook:** *"Spin a compass needle any way you want—why does it ALWAYS point back toward the North Pole?"*
- **Core Kid-Friendly Takeaway:** Earth itself acts like a giant invisible bar magnet wrapped in a magnetic field, gently tugging every compass needle into alignment to guide explorers across oceans and trails!
- **AI Visual Style / Scene Idea:** Adventure explorer kid holding a gleaming brass compass in a forest; glowing golden-blue magnetic loops rise from Earth's poles and gently nudge the needle north.

#### Ep 43. How Bubble Wrap Was Supposed to Be Fancy Wallpaper!
- **3-Second Hook:** *"Pop! Pop! Did you know your favorite popping plastic was originally invented to go on your bedroom WALL?!"*
- **Core Kid-Friendly Takeaway:** Two inventors tried making bumpy 3D plastic wallpaper in 1957—nobody wanted it on their walls, so they turned it into protective cushion wrap for fragile packages!
- **AI Visual Style / Scene Idea:** Silly inventor workshop with sparkly puffed-up bubble sheets peeling off a wall and wrapping snugly around a smiling porcelain teacup inside a cardboard box.

---

### Series 5: Human Body & Everyday Science (7 Episodes)

#### Ep 44. Why Do Your Stomach Muscles Growl When You're Hungry?!
- **3-Second Hook:** *"Who's roaring inside your tummy right before lunch—is there a tiny lion in there?!"*
- **Core Kid-Friendly Takeaway:** Even when empty, your stomach and intestines squeeze air and digestive juices along to sweep up crumbs, echoing like water sloshing through a hollow pipe!
- **AI Visual Style / Scene Idea:** Friendly translucent cartoon kid holding their tummy; inside, cheerful sweeping broom-bubbles squeeze air pockets through a curvy pink roller-coaster tube making funny musical *grumble* notes.

#### Ep 45. Why Do Onions Make Grown-Ups Cry?!
- **3-Second Hook:** *"Why does chopping one little onion make tough grown-ups burst into tears?!"*
- **Core Kid-Friendly Takeaway:** Onions store a mild invisible gas defense to stop hungry bugs; when sliced, the mist floats up to your eyes, and your tear glands wash it right out!
- **AI Visual Style / Scene Idea:** Cute cartoon purple onion wearing a tiny knight helmet puffing harmless glittery green cloudlets upward, while friendly little eye-sprinklers wash them away with sparkling tear drops.

#### Ep 46. Why Does Your Skin Wrinkle Like a Raisin in the Bath?!
- **3-Second Hook:** *"Stay in the tub too long and your fingers turn into prunes—is your skin soaking up water like a sponge?"*
- **Core Kid-Friendly Takeaway:** Actually, your nervous system *purposely* shrinks blood vessels under wet fingertips to make wrinkly treads—just like rain-tire grooves that help you grip slippery soap and toys!
- **AI Visual Style / Scene Idea:** Cheerful kid in a bubble bath inspecting wrinkly fingers; zoom-in turns finger wrinkles into tiny super-grip rubber tire treads catching a slippery rubber ducky.

#### Ep 47. Why Do You Hiccup—and What's Happening Inside?
- **3-Second Hook:** *"Hic! Why does your chest suddenly jump when you eat your favorite pizza too fast?!"*
- **Core Kid-Friendly Takeaway:** Below your lungs sits a bouncy breathing muscle called the **diaphragm**; if it gets tickled or rushed, it spasms and snaps your vocal flap shut with a funny *HIC!*
- **AI Visual Style / Scene Idea:** Bright kid-friendly body diagram showing fluffy pink lungs sitting on a trampoline-like muscle that accidentally does a sudden boing, popping a cute cartoon *HIC!* bubble.

#### Ep 48. Why Is the Sky Blue During the Day and Red at Sunset?
- **3-Second Hook:** *"Sunlight looks white or yellow—so who painted the daytime sky bright blue and sunsets fiery orange?!"*
- **Core Kid-Friendly Takeaway:** Sunlight holds every rainbow color; daytime air scatters short blue light waves everywhere overhead, while sunset light travels through thicker air that leaves reds and oranges shining through.
- **AI Visual Style / Scene Idea:** Vibrant mountain meadow shifting from noon to sunset; bouncy short blue light-sparkles scatter across the high sky while long orange-red ribbons glide straight to a kid's eyes at dusk.

#### Ep 49. How Do Your Bones Heal Like Magic When They Break?
- **3-Second Hook:** *"Wait—if a wooden chair snaps, it stays broken forever, so how does a broken arm glue itself back together?!"*
- **Core Kid-Friendly Takeaway:** Bones are alive! Special builder cells rush to a fracture, spin a soft collagen cushion, and lay down fresh calcium minerals until the bone is strong again.
- **AI Visual Style / Scene Idea:** Friendly glowing X-ray view of a kid's arm; tiny hard-hat builder cells with wheelbarrows of white calcium bricks patch a crack smoothly while the kid waves from outside.

#### Ep 50. Why Do We Yawn—and Why Is It Contagious?!
- **3-Second Hook:** *"Try watching this video without yawning once... wait, why do yawns jump from person to person?!"*
- **Core Kid-Friendly Takeaway:** Yawning stretches your jaw and draws cool air to wake up or cool down your brain—and seeing someone else yawn triggers mirror-empathy circuits in our social brains!
- **AI Visual Style / Scene Idea:** Cozy afternoon classroom where one sleepy puppy yawns, sending floating pastel-blue "yawn sparkles" across the room to a kid and a parrot who yawn too!

---

### Series 6: World Wonders & Ancient Civilizations (10 Episodes)

#### Ep 51. How Did Ancient Egyptians Move Pyramid Stones Without Cranes?!
- **3-Second Hook:** *"Each Great Pyramid block weighed as much as two cars—and there were NO bulldozers in ancient Egypt!"*
- **Core Kid-Friendly Takeaway:** Thousands of skilled Egyptian workers dragged massive limestone blocks on wooden sleds over *wet sand*—because adding just the right amount of water cuts friction in half!
- **AI Visual Style / Scene Idea:** Sunlit desert beside the Nile; teams of cheerful workers pour water jars onto sand in front of a wooden sled sliding smoothly up a gentle sand ramp toward a gleaming white-limestone pyramid.

#### Ep 52. The Rose-Red City Carved Inside a Desert Cliff! (Petra)
- **3-Second Hook:** *"Walk through a narrow dark rock canyon in Jordan—and suddenly a giant pink palace pops out of the mountain!"*
- **Core Kid-Friendly Takeaway:** The Nabataean people carved Petra straight into rose-red sandstone cliffs over 2,000 years ago and built clever rock pipes to bring fresh water into the desert!
- **AI Visual Style / Scene Idea:** Dramatic 9:16 walk emerging from a tall shadowy canyon slit into a blazing sunlit pink stone facade (*Al-Khazneh*) glowing like carved rose gold.

#### Ep 53. Why Does the Leaning Tower of Pisa Not Fall Over?!
- **3-Second Hook:** *"This famous Italian tower has been tilting sideways for 800 years—how hasn't it tipped over yet?!"*
- **Core Kid-Friendly Takeaway:** Built on squishy clay soil, the Tower of Pisa started leaning mid-construction; builders adjusted upper floors slightly, and modern engineers safely scooped soil under the high side to keep it balanced!
- **AI Visual Style / Scene Idea:** Whimsical sunny Italian piazza; a cream-marble tower leans playfully to one side like it's peeking around a corner while tiny toy weights gently steady its base.

#### Ep 54. Machu Picchu: The Cloud City Built With Zero Glue!
- **3-Second Hook:** *"How do stone walls high in Peru's earthquakes stay locked together for 500 years without a drop of mortar?!"*
- **Core Kid-Friendly Takeaway:** Inca stone-masons carved giant granite blocks to interlock like custom 3D jigsaw puzzles so tightly you can't even slip a sheet of paper between them!
- **AI Visual Style / Scene Idea:** Misty green Andes mountain peaks where cute llamas stroll past glowing interlocking puzzle-shaped grey stone walls that wiggle safely and snap back together.

#### Ep 55. The Great Wall of China Used Sticky Rice to Stick Stones!
- **3-Second Hook:** *"Did you know ancient builders mixed sticky RICE soup into the mortar of the Great Wall of China?!"*
- **Core Kid-Friendly Takeaway:** Ming-era builders mixed boiled sticky rice flour with lime mortar, creating an extra-strong natural glue that survived wind, rain, and centuries on steep mountains!
- **AI Visual Style / Scene Idea:** Sweeping misty mountain ridge with the winding Great Wall; cheerful ancient builders stir a steaming pot of rice paste and brush it neatly between sturdy bricks.

#### Ep 56. Angkor Wat: The Giant Jungle Temple Surrounded by a Moat!
- **3-Second Hook:** *"Why did ancient Cambodian builders dig a giant swimming-pool moat all the way around Angkor Wat?!"*
- **Core Kid-Friendly Takeaway:** Built 900 years ago in Cambodia, Angkor Wat's giant water moat wasn't just pretty—it held steady underground moisture so the sandy soil beneath the heavy stone towers wouldn't sink!
- **AI Visual Style / Scene Idea:** Glowing pink sunrise reflection of five lotus-bud stone towers shimmering across a mirror-calm blue moat ringed by emerald tropical trees.

#### Ep 57. The Mysterious Giant Statues of Easter Island (Moai)
- **3-Second Hook:** *"How did islanders move giant stone statues tall as giraffes across a rocky island without wheels?"*
- **Core Kid-Friendly Takeaway:** Rapa Nui builders may have tied ropes to the Moai statues and rocked them side-to-side so the giant stones literally "walked" down dirt roads like heavy refrigerators!
- **AI Visual Style / Scene Idea:** Sunny green Pacific island hills; playful animated ropes wiggle a big friendly stone Moai head left-right-left as it "walks" step by step down a coastal path.

#### Ep 58. How Roman Roads Lasted 2,000 Years Without Potholes!
- **3-Second Hook:** *"Why do some modern streets get bumpy potholes in a year while ancient Roman roads still exist today?!"*
- **Core Kid-Friendly Takeaway:** Roman engineers built roads like giant layered cakes—big drainage rocks on bottom, gravel in the middle, and curved flat paving stones on top so rain rolled right off!
- **AI Visual Style / Scene Idea:** Slice-view 3D animation building a layered Roman road like a colorful stone sandwich while playful raindrops slide neatly into side gutters.

#### Ep 59. The Ancient Greek Lighthouse That Guided Ships From Miles Away! (Alexandria)
- **3-Second Hook:** *"Long before electric bulbs, how did an ancient lighthouse shine bright enough for sailors miles out at sea?"*
- **Core Kid-Friendly Takeaway:** The Lighthouse of Alexandria used a roaring fire at night and polished bronze mirrors by day to bounce bright beams far across the Mediterranean waves!
- **AI Visual Style / Scene Idea:** Towering tiered white-marble lighthouse beside sparkling harbor waves; a giant polished golden mirror bounces a warm sunbeam across the sea to guide a wooden sailboat home.

#### Ep 60. The Underground Clay Army Guarding an Emperor! (Terracotta Warriors)
- **3-Second Hook:** *"In 1974, farmers digging a water well in China accidentally found 8,000 life-sized clay statues underground!"*
- **Core Kid-Friendly Takeaway:** Over 2,200 years ago, artists crafted thousands of terracotta soldiers, horses, and chariots for China's first emperor—and remarkably, almost every clay face has a unique expression!
- **AI Visual Style / Scene Idea:** Warm lantern-lit underground chamber; rows of finely sculpted colorful clay soldiers and gentle clay horses stand neatly in formation, zooming in on their varied smiling and serious expressions.

---

## 3. Reusable AI Production Prompt Templates

Use these copy-paste master templates to maintain a **cohesive brand identity** across all 60 episodes and keep daily batching under 30 minutes per video pair.

### 3.1 Consistent Visual / Image Generation Prompt Template (9:16 Vertical)
Use this prompt for every scene image (6–7 scenes per short) so your channel looks like an unmistakable animated kids' show:

```text
[STYLE ANCHOR]
Vibrant 3D Pixar-meets-storybook illustration style, soft rounded shapes, rich tactile textures, warm cinematic golden lighting, joyful kid-friendly expressions, saturated jewel-tone color palette.

[COMPOSITION & SAFE ZONES]
Vertical 9:16 aspect ratio (1080x1920), hero subject centered in the upper-middle 60% of the frame, clean uncluttered lower third reserved for burned-in subtitles, dynamic depth of field.

[SCENE DESCRIPTION]
<Insert Episode Scene Action: e.g., "Young Aryabhata in simple ancient Indian cotton robes drawing a glowing golden circle 0 in shimmering sand inside a starry rooftop observatory, fireflies floating nearby">

[STRICT CONSTRAINTS]
No text, no watermarks, no scary/violent elements, no distorted hands or extra limbs, consistent warm storybook atmosphere.
```

> **Pro Tip — Host Mascot Option:** To skyrocket brand recognition, add a recurring tiny mascot in every scene (e.g., *"accompanied by Pip, a tiny cute brass telescope owl wearing a red scarf"* or *"a curious little glowing firefly with big eyes"*).

---

### 3.2 Voiceover Script & Tone Prompt Template (For ChatGPT / Claude / Gemini)
Feed any episode row from Section 2 into this prompt to output a timed 45-second script ready for TTS + subtitles:

```text
Write a 45-second educational YouTube Shorts & Instagram Reels voiceover script for children aged 4-10 based on:
- Title: <EPISODE TITLE>
- 3-Second Hook: <HOOK>
- Core Takeaway: <TAKEAWAY>
- Visual Concept: <SCENE IDEA>

Requirements:
1. Total length: strictly 68 to 86 spoken words across 7 scenes of 9-13 words each (~28-32 seconds at enthusiastic storyteller pace).
2. Structure into 6 timed scenes:
   - Scene 1 (0-4s): Immediate curiosity hook (use the hook verbatim or punchier).
   - Scene 2-5 (4-39s): 1 clear, vivid mini-story with playful sound words ("WHOOSH!", "DING!", "BOING!") and simple words a 6-year-old understands.
   - Scene 6 (39-45s): Memorable takeaway + 1 fun question to spark parent-child chat (DO NOT say "like and subscribe").
3. Output for each scene:
   - [Timestamp]
   - Spoken Narration
   - 2-4 word Burned-in Subtitle Chunks (ALL CAPS or Title Case)
   - Detailed AI Image Prompt using our 3D Pixar-storybook 9:16 template
   - SFX cue (chime, sparkle, whoosh, splash).
```

**TTS Voice Direction (ElevenLabs / Edge-TTS / OpenAI TTS):**
- **Voice Profile:** Warm, bright, expressive storyteller (e.g., `en-IN-NeerjaExpressiveNeural` or `en-US-AnaNeural` / `en-GB-MaisieNeural` in `edge-tts`, or a warm friendly narrator at `rate="+4%"`, `pitch="+2Hz"`).
- **Audio Mix:** Voice at **-3 dB peak**, upbeat marimba/kalimba/light-orchestral music bed at **-20 dB**, playful SFX pops at **-12 dB**.

---

### 3.3 Caption & Hashtag Formula (YouTube Shorts & Instagram Reels)

#### YouTube Shorts Formula
- **Title (<= 70 visible chars, front-loaded curiosity, no `#shorts` suffix):** `[Emoji] <Punchy Question or Fact>!`  
  *Example:* `⏳ Ancient India's Giant Stone Clock! (Konark)`
- **Description (2 lines + tags):**
  ```text
  Did you know the carved wheels of Odisha's Konark Sun Temple actually work as real sundials? ☀️🛞
  Perfect bite-sized learning for curious kids ages 4-10!

  #shorts #kidslearning #indianhistory #funfactsforkids #ancientindia #educationalshorts
  ```
- **Settings:** Audience = *No, it's not made for kids* (`selfDeclaredMadeForKids=False`, comments enabled for family/parent viewers) · Category = *Education*.

#### Instagram Reels Formula (Parent-Discovery & Share Driven)
- **Cover Text (3 words max, centered in 1:1 square crop):** `STONE CLOCK TEMPLE!`
- **Caption Template:**
  ```text
  [1-Line Wonder Hook for Parents & Kids] ✨
  Wait until you see how the 24 stone wheels of Konark actually tell time using sunlight! ☀️🛞

  [2-Sentence Mini Lesson]
  Built over 750 years ago in Odisha, India, the Konark Sun Temple looks like a giant chariot pulled by 7 stone horses—and its carved wheel spokes cast shadows like real sundials.

  [Conversation & Save CTA]
  💬 Ask your little explorer: "Would you want a stone chariot clock in our backyard?"
  🔖 Save this Reel for bedtime curiosity & send it to a parent who loves screen-smart learning!

  #KidsLearning #FunFactsForKids #IndianHistory #AncientIndia #CuriousMinds #ParentingTips #HomeschoolIdeas #STEMForKids #StorytimeReels #LittleExplorers
  ```

---

## 4. Complete 30-Day Launch Calendar (2 Videos/Day = 60 Uploads)

> **Calendar Rhythm:**  
> - **Slot 1 (Morning):** Series 1 (*Indian History, Culture & Legends*, 20 eps) + Series 6 (*World Wonders & Ancient Civilizations*, 10 eps)  
> - **Slot 2 (Afternoon):** Series 2 (*Space*, 8 eps) + Series 3 (*Animals*, 8 eps) + Series 4 (*Inventions*, 7 eps) + Series 5 (*Body & Science*, 7 eps)

| Day | Slot 1 (Morning — History, Heritage & Wonders) | Slot 2 (Afternoon — Space, Nature, Inventions & Science) |
| :---: | :--- | :--- |
| **Day 1** | **Ep 2:** How Ancient India Gave the World ZERO! *(Indian History)* | **Ep 21:** Why Doesn't the Moon Fall on Our Heads?! *(Space)* |
| **Day 2** | **Ep 1:** The 5,000-Year-Old Toy City of Harappa *(Indian History)* | **Ep 29:** Why Do Octopuses Have THREE Hearts & Blue Blood?! *(Animals)* |
| **Day 3** | **Ep 51:** How Ancient Egyptians Moved Pyramid Stones *(World Wonders)* | **Ep 37:** How Burrs on a Dog's Fur Invented Velcro! *(Inventions)* |
| **Day 4** | **Ep 5:** The Giant Stone Chariot That Tells Time! (Konark) *(Indian History)* | **Ep 44:** Why Do Your Stomach Muscles Growl?! *(Body & Science)* |
| **Day 5** | **Ep 8:** Panchatantra: The Clever Bunny & the Grumpy Lion *(Indian Fable)* | **Ep 23:** How Chandrayaan-3 Landed Near Moon's South Pole! *(Space)* |
| **Day 6** | **Ep 52:** The Rose-Red City Carved Inside a Cliff! (Petra) *(World Wonders)* | **Ep 30:** How Do Bees Talk by Dancing? *(Animals)* |
| **Day 7** | **Ep 3:** The Warrior King Who Chose Kindness (Ashoka) *(Indian History)* | **Ep 38:** How an 11-Year-Old Invented the Popsicle! *(Inventions)* |
| **Day 8** | **Ep 6:** The Ancient Mega-Library of Nalanda *(Indian History)* | **Ep 48:** Why Is the Sky Blue & Sunset Red? *(Body & Science)* |
| **Day 9** | **Ep 53:** Why Doesn't the Leaning Tower of Pisa Fall?! *(World Wonders)* | **Ep 22:** What If You Tried to Stand on Jupiter? *(Space)* |
| **Day 10** | **Ep 4:** The Queen Who Leaped on Horseback! (Lakshmibai) *(Indian History)* | **Ep 31:** Tiny Shrimp With a Rocket-Fast Punch! *(Animals)* |
| **Day 11** | **Ep 10:** The Iron Pillar That Never Rusts! (Delhi) *(Indian History)* | **Ep 39:** How Do Airplanes Stay Up If They Weigh Tons?! *(Inventions)* |
| **Day 12** | **Ep 54:** Machu Picchu: Cloud City Built Without Glue! *(World Wonders)* | **Ep 45:** Why Do Onions Make Grown-Ups Cry?! *(Body & Science)* |
| **Day 13** | **Ep 7:** Chanakya: Clever Teacher Who Built an Empire *(Indian History)* | **Ep 25:** Saturn's Rings Are Made of Space Snowballs! *(Space)* |
| **Day 14** | **Ep 13:** Living Root Bridges of Meghalaya *(Indian Heritage)* | **Ep 33:** How Trees Secretly Chat Underground! *(Animals & Nature)* |
| **Day 15** | **Ep 55:** Great Wall of China Used Sticky Rice! *(World Wonders)* | **Ep 42:** How Does a Magnet Know Which Way Is North?! *(Inventions)* |
| **Day 16** | **Ep 14:** How Ancient India Invented Chess! (Chaturanga) *(Indian Culture)* | **Ep 46:** Why Does Your Skin Wrinkle in the Bath?! *(Body & Science)* |
| **Day 17** | **Ep 11:** The Upside-Down Water Palace! (Rani ki Vav) *(Indian Heritage)* | **Ep 24:** Why Do Stars Twinkle (When Planets Don't)? *(Space)* |
| **Day 18** | **Ep 56:** Angkor Wat: Giant Jungle Temple & Moat! *(World Wonders)* | **Ep 32:** Why Do Cats Always Land on Their Feet? *(Animals)* |
| **Day 19** | **Ep 9:** Panchatantra: Monkey Who Left His Heart on a Tree! *(Indian Fable)* | **Ep 40:** Why Helicopters Need That Little Tail Spinner! *(Inventions)* |
| **Day 20** | **Ep 12:** Temple Carved From ONE Mountain! (Ellora) *(Indian Heritage)* | **Ep 47:** Why Do You Hiccup—and What's Inside? *(Body & Science)* |
| **Day 21** | **Ep 57:** Mysterious Walking Statues of Easter Island *(World Wonders)* | **Ep 26:** A Day on Venus Is Longer Than Its Year! *(Space)* |
| **Day 22** | **Ep 15:** The Musical Stone Pillars of Hampi *(Indian Heritage)* | **Ep 34:** Why Don't Penguins' Feet Freeze on Ice?! *(Animals)* |
| **Day 23** | **Ep 19:** Sushruta: Ancient Doctor & Lotus Leaves *(Indian History)* | **Ep 41:** How Traffic Lights Learned to Think! *(Inventions)* |
| **Day 24** | **Ep 58:** How Roman Roads Lasted 2,000 Years! *(World Wonders)* | **Ep 49:** How Do Broken Bones Heal Like Magic? *(Body & Science)* |
| **Day 25** | **Ep 17:** Chhatrapati Shivaji's Unsinkable Sea Fort! *(Indian History)* | **Ep 27:** What Happens Inside a Black Hole? *(Space)* |
| **Day 26** | **Ep 18:** Tansen: Musician Who Sang for Rain & Dawn! *(Indian Culture)* | **Ep 35:** The Gecko's Sticky-Free Superpower Feet! *(Animals)* |
| **Day 27** | **Ep 59:** Ancient Lighthouse of Alexandria *(World Wonders)* | **Ep 43:** Bubble Wrap Was Meant to Be Wallpaper! *(Inventions)* |
| **Day 28** | **Ep 16:** The Giant Stone Clock of Jaipur! (Jantar Mantar) *(Indian History)* | **Ep 50:** Why Do We Yawn—and Why Is It Contagious?! *(Body & Science)* |
| **Day 29** | **Ep 60:** Underground Clay Army of China *(World Wonders)* | **Ep 28:** You Are Literally Made of Stardust! *(Space)* |
| **Day 30** | **Ep 20:** Why Sir C.V. Raman Stared at the Blue Sea! *(Indian History)* | **Ep 36:** Why Do Elephants Flap Their Ears? *(Animals)* |
