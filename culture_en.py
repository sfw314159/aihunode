# -*- coding: utf-8 -*-
"""English reading of the culture boards (V1.66 bilingual).

Keyed by board id; each entry is the English twin of ``culture.BOARDS[bid]["groups"]``:
same order, same item count, item i of group g answers item i of group g in Chinese.
Rendered in English mode as "English line + grey Chinese original" (中英对照).
"""

GROUPS_EN = {
    "devflow": [
        ("1 Evidence first", [
            "Separate the symptom from the root cause before anything else. User says \"the card is gone\": check the source for that card, then check the layout whitelist.",
            "Test: you can point at a specific line of code or a log timestamp — not \"maybe a cache issue\".",
            "Pitfall: in v131 the power-guard card \"vanished\"; the real cause was the relayout whitelist order=[0..5,7..9] missing 6, so the card got setVisible(False).",
        ]),
        ("2 Keep a way back · back up before touching", [
            "Copy a timestamped backup before editing any main file, e.g. main.py.v130bak_20261203_143130.",
            "Test: backup byte count equals the pre-edit size.",
            "Pitfall: a one-off patch script matched another def with the same name and wiped a whole class header; restored in five minutes from the backup.",
        ]),
        ("3 Surgical patches, small steps", [
            "Change one logic point at a time and verify immediately — no \"while I'm in here\" edits.",
            "Test: a single diff stays under a couple of hundred lines and can be described in one sentence.",
            "Pitfall: large rewrites make it impossible to tell which step introduced the bug.",
        ]),
        ("4 Headless self-test", [
            "Run assertions without opening the UI: pure functions, parsers, multilingual output — print everything and compare.",
            "Test: every assertion prints the expected value; a non-zero exit with complete output is still readable (Qt sometimes crashes on exit).",
            "Pitfall: \"no error thrown\" is not enough — the script must print actual values for eyeball comparison.",
        ]),
        ("5 Syntax check · py_compile", [
            "python -m py_compile main.py costs tens of milliseconds and saves one wasted build.",
            "Test: no SyntaxError, no TabError.",
        ]),
        ("6 Build · PyInstaller", [
            "python -m PyInstaller PiNodeGuardian.spec --noconfirm --distpath dist_v132 --workpath build_v132",
            "Test: the exe appears in dist and its size is close to the previous build (a sudden shrink usually means missing files).",
            "Pitfall: any new .py module must be imported by the main program, otherwise it is not bundled.",
        ]),
        ("7 Incremental deploy · merge, never overwrite", [
            "Overwrite program files only; settings.json must merge missing fields instead of being replaced wholesale.",
            "Test: after deploy, lang, disclaimer_agreed and other user preferences are still there.",
            "Pitfall: a wholesale overwrite in v131 reset lang from en to zh; half an hour wasted on the Chinese UI.",
        ]),
        ("8 Restart and verify", [
            "Stop the old process first (filter by path, e.g. *v132*), then start the new exe; confirm the single-instance mutex works.",
            "Test: process Path points at the new folder, window title shows the correct version.",
        ]),
        ("9 Screenshot per language", [
            "PrintWindow captures come out vertically flipped — fix with System.Drawing RotateFlip(RotateNoneFlipY); Rotate180 mirrors it instead.",
            "Test: one shot per language; card titles, status words, buttons and log notes must show no other language.",
            "Pitfall: testing only Chinese and English let English keys leak in the Portuguese / Arabic builds.",
        ]),
        ("Guardrails", [
            "Passwords and AI keys never touch disk; enter them at runtime. Config files hold read-only credentials only.",
            "Never actively stop tunnel or network-related processes.",
            "Keep old files as markers: do not delete, do not rename.",
        ]),
    ],

    "classics": [
        ("Shared tier · five universally legible points", [
            "Oneness of heaven and humanity / Dao follows nature — the earliest ecological ethic, matching today's climate agenda.",
            "Ren and Li — turning \"how people get along\" into operable ethics, not abstract morality.",
            "Harmony in diversity / the Mean — a methodology for coexistence, with more sense of measure than \"inclusion\".",
            "Unity of knowing and doing — a philosophy of practice against empty talk; any culture can pick it up.",
            "Chan — cultivation of mind, across religions and languages.",
        ]),
        ("Vol 1 · Zhouyi (Book of Changes)", [
            "64 hexagram cards: image, judgment, line texts; Qian and Kun read in depth.",
            "Famous lines from the Xici: \"one yin, one yang — that is the Dao\"; \"when exhausted, change; changing, then flow; flowing, then last\".",
            "Method: see the image, read the text, then land on \"which line this matter sits at\".",
            "Mnemonic: image, text, change, divination — none of the four neglected.",
        ]),
        ("Vol 2 · Huangdi Neijing (Inner Canon)", [
            "Key chapters: On Innate Truth in Antiquity; Great Treatise on Regulating Spirit through the Four Qi.",
            "Core: follow yin-yang, harmonize with methods and numbers, moderate food and drink, keep regular hours, avoid strain.",
            "Companion: cross-table of the 24 solar terms and the 12 double-hours (meridian clock).",
            "Mnemonic: follow the four seasons, tune the routine, treat before illness.",
        ]),
        ("Vol 3 · Yinfu Jing (300+ characters, close reading)", [
            "Three parts: holding the One to expound the Dao / enriching the state and the people to expound method / strong troops to expound technique.",
            "Key lines: \"observe heaven's Dao, hold heaven's course — that is all\"; \"heaven's nature is man; man's heart is the pivot\"; \"five thieves in the heart, applied to heaven\".",
            "Commentaries side by side: where Li Quan, Zhang Guo and Zhu Xi differ, listed separately.",
            "Mnemonic: observe heaven, hold heaven; the pivot is in the heart.",
        ]),
        ("Vol 4 · Four Books and Five Classics", [
            "Four Books: The Great Learning (three principles, eight steps), The Mean (the mean and sincerity), Analects, Mencius.",
            "Five Classics: Songs, Documents, Rites, Changes, Spring and Autumn — key lines and background from each.",
            "Method: The Great Learning first for the frame, then Analects for practice, then Mencius for spirit.",
            "Mnemonic: investigate, know, be sincere, be right; cultivate, regulate, govern, pacify.",
        ]),
        ("Vol 5 · Wang Yangming's mind philosophy", [
            "Three lines: mind is principle; knowing and doing are one; restore innate goodness.",
            "Four-line teaching: no good, no evil — the substance of mind; good and evil — movement of intent; knowing good and evil — conscience; doing good and removing evil — investigating things.",
            "Selections from Chuanxilu: tempering in affairs, breaking the thief in the heart.",
            "Mnemonic: temper in affairs, verify in the heart.",
        ]),
        ("Vol 6 · Three Buddhist sutras", [
            "Heart Sutra: the full 260 characters with pinyin and pauses, line-by-line plain reading.",
            "Diamond Sutra: 32-section structure; key line \"let the mind arise without dwelling anywhere\".",
            "Platform Sutra of the Sixth Patriarch: chapters on origins and prajna; core \"buddha-nature is originally pure\".",
            "Mnemonic: see through the five aggregates; dwell nowhere.",
        ]),
        ("Vol 7 · Qimen Zhigui (specialized, not for beginners)", [
            "Board: nine palaces, eight gates (rest, life, harm, delay, scenery, death, terror, open), nine stars (Tianpeng to Tianying), eight spirits.",
            "Casting: yang and yin dun, three primes, supernal spirit and qi joining, split-patch method, with a step-by-step worked example.",
            "Judgement: how to pick the useful spirit; basic reading of gate-star-spirit combinations.",
            "Statement: system and lineage only, no fortune promises; \"auto-cast by double-hour\" still undecided.",
        ]),
        ("Living tier · hands-on units", [
            "Seasonal food care: one soup and one tea per solar term.",
            "Calligraphy: start from the eight methods of \"yong\", one character a week.",
            "Guqin / tea: listen to a piece, brew a pot — feel first, explain later.",
        ]),
    ],

    "food": [
        ("Eight great cuisines · one line each", [
            "Lu — savory freshness as the base, liberal stock; heat techniques: braise, quick-fry, slow-simmer.",
            "Chuan — one dish, one style; a hundred dishes, a hundred flavors; beyond mala there are fish-fragrance, odd-flavor and burnt-chili.",
            "Yue (Cantonese) — clear but not bland, fresh but not common; original taste and wok hei.",
            "Min (Fujian) — soup dishes excel; red wine lees and shrimp oil; \"one soup, ten variations\".",
            "Su (Jiangsu) — fine knife work; heavy sauce and light taste side by side.",
            "Zhe — fresh, light and tender; West Lake vinegar fish and Dongpo pork as flagships.",
            "Xiang (Hunan) — fragrant-hot and sour-hot; cured meats and steamed dishes show the craft.",
            "Hui (Anhui) — heavy oil, heavy color, heavy heat; good at braising and stewing.",
        ]),
        ("Everyday ratios · follow directly", [
            "Braised (hongshao): light soy 2 : dark soy 0.5 : sugar 1 : cooking wine 1; add water to cover, simmer 25–35 min to reduce.",
            "Sweet and sour: sugar 2 : vinegar 2 : light soy 1 : water 4; thicken lightly with starch water at the end.",
            "Fish-fragrance: pickled chili 1 : sugar 1.5 : vinegar 1.5 : light soy 1 : garlic, ginger, scallion to taste.",
            "Steamed fish: steam once the water boils, 8 min for a 500 g fish, rest off heat 2 min, pour hot oil then seasoned soy.",
            "Poached shrimp: boiling water with ginger, scallion and wine; pull out when red and curled (about 90 s); ice bath for bounce.",
        ]),
        ("Three iron rules of heat", [
            "Hot pan, cool oil: heat until faint smoke, then add oil — non-stick and fragrant.",
            "Add in batches: too much at once drops the temperature, water comes out and wok hei never forms.",
            "Salt twice: base seasoning while cooking, top-up before serving, so it never turns too salty.",
        ]),
        ("Local snacks by region", [
            "North: jianbing guozi, roujiamo, ludagun, hulatang.",
            "Jiangnan: xiaolongbao, shengjian, yangchun noodles, qingtuan.",
            "Sichuan–Chongqing: dandan noodles, chaoshou, bobo chicken, sour-hot noodles.",
            "Lingnan: rice rolls, shrimp dumplings, wonton noodles, double-skin milk.",
            "Northwest: beef noodles, mutton paomo, liangpi, roast baozi.",
        ]),
        ("What to eat today · random pool", [
            "Quick, 15 min: tomato-egg stir, garlic broccoli, scallion-oil noodles, egg fried rice.",
            "One pot: beef brisket with potato, braised chicken, bean-braised noodles, sour-cabbage fish.",
            "Light: steamed bass, blanched choy sum, winter-melon meatball soup.",
            "Craving soup: tomato-egg, nori and shrimp, yam and pork rib.",
        ]),
    ],

    "sound": [
        ("Voices of the world", [
            "Gregorian chant (European monasteries) — single voice, no accompaniment; what you hear is the room.",
            "Khoomei / long song (Mongolian plateau) — one voice, two parts; the openness of the grassland.",
            "Suzhou pingtan and Kunqu shuimo aria (China) — one phrase, three sighs; the word itself is music.",
            "Gospel choir (the Americas) — the power of collective harmony.",
        ]),
        ("Instrumental voices", [
            "Guqin \"Flowing Water\" (China) — harmonics like dripping water; the instrument with the most negative space.",
            "Shakuhachi / Noh (Japan) — breath and pause inside a single tone.",
            "Sitar (India) — microtonal slides, raga improvisation.",
            "Unaccompanied cello suites (Europe) — a complete architecture in one instrument.",
        ]),
        ("Sounds of nature", [
            "Rain in bamboo / eaves dripping (East Asia) — best for reading and writing.",
            "Plateau wind and prayer flags (Tibet) — low-frequency wind noise, deep focus.",
            "Waves and reefs (islands) — steady rhythm, good for sleep.",
            "Morning birdsong (temperate forest) — for waking up, not for late night.",
        ]),
        ("World music · crossover", [
            "Celtic folk (Ireland / Scotland) — pipes and harp, strongly narrative.",
            "Flamenco (Spain) — guitar, palmas and footwork.",
            "West African drumming — polyrhythm, best clapped along.",
            "Andean panpipes (South America) — the emptiness and austerity of the plateau.",
        ]),
        ("How to use", [
            "Tap \"Preview\" opens the system browser or music app; nothing plays inside this program.",
            "Only the name, source and reason are listed — no lyrics, to stay clear of copyright issues.",
            "If no previewable version is found, only the text introduction is kept.",
        ]),
    ],

    # V1.66.6 新增：公益事业 / 食音书院（英文对照，行数与中文逐条对应）
    "charity": [
        ("1 Rural digital education", [
            "Install the Guardian at village schools, co-ops and small farms: one old PC is enough; the guide is written for non-technical people, no command line needed.",
            "Content stays in a local knowledge base: farming technique, solar terms, basic hygiene, basic law — all usable offline.",
            "Pass/fail: they can restart and recover it themselves, with no technician on site.",
        ]),
        ("2 Open source, free of charge", [
            "Client and docs are open source: anyone may download, use and redistribute, free of charge.",
            "No paywall, no crippled tier, no locking users' data.",
            "Pass/fail: still self-deployable after going offline, changing machines or moving city — no central account needed.",
        ]),
        ("3 Transparent and compliant", [
            "Every donation and expense is itemised in a public ledger that can be exported and audited.",
            "Hard red lines: no collecting or forwarding money for others, no lending of accounts, no ID-card or face data, no funds pool.",
            "Pass/fail: any expense traces to a timestamp, a purpose and a person in the ledger.",
        ]),
        ("Principles", [
            "Make it usable for people first, talk about scale later; save every cent we can.",
            "Promise no results — deliver method and evidence only.",
        ]),
    ],
    "shiyin": [
        ("1 Food · daily meals", [
            "Eat with the seasons: spring feeds the liver, summer the heart, autumn the lungs, winter the kidneys — translated into concrete ingredients and heat.",
            "One home-style method from each of the eight great cuisines, explaining why it is cooked this way, not chasing plating tricks.",
            "Pass/fail: it cooks, it can be repeated, and it is not ruined the next day.",
        ]),
        ("2 Sound · steady the mind", [
            "Five-tone scale and breath work: the five tones matched to five organs is taught as culture only, never as a medical claim.",
            "Chanting and reading aloud: classical texts read by phrase breaks and tonal patterns — get the characters right first, then the flavour.",
            "Pass/fail: after two weeks you can hear your own breath getting longer.",
        ]),
        ("3 Classics · the backbone", [
            "Read a little, not a lot: one piece a week, original text with pinyin and phrase breaks, plus a plain-language gloss and one takeaway line.",
            "Two tiers: the shared tier is open to anyone, the specialist tier covers origins and system.",
            "Pass/fail: you can explain one piece to a layperson in your own words.",
        ]),
        ("Academy rules", [
            "Online handouts are free; offline small classes only cover venue and material cost.",
            "No ranks or titles, and no fees for so-called secret transmissions.",
        ]),
    ],
    "market": [
        ("1 · Market positioning", [
            "One line: the world's largest second-hand goods trading market — jewellery, watches, bag accessories, ethnic silver and assorted old pieces all on the shelf.",
            "Say what second-hand means up front: an item has changed hands, so its history (when and at what price it sold, who authenticated it) must be traceable.",
            "Pass/fail: for any listing you can point to the last sale record and authentication number, not a seller's verbal claim.",
        ]),
        ("2 · Intake and authentication", [
            "Three condition grades: A as-new, B shows use, C clearly worn; every flaw is photographed and filed.",
            "Authentication is never self-declared: third-party labs only, report numbers can be checked back; if two labs differ by one grade or more, that must be published.",
            "Pass/fail: the report matches the item, and the number verifies on the lab side.",
        ]),
        ("3 · Pricing and settlement", [
            "Prices come only from public sales and authentication results — no shill bidding, no fake 'last one left'.",
            "Money moves through licensed channels; the platform holds no fund pool, does no collection on behalf of others, and sells no buy-back style financial products.",
            "Pass/fail: every sale exports price, date, authentication number and channel reference, and all four reconcile.",
        ]),
        ("4 · Compliance red lines", [
            "No protected materials: ivory, rhino horn, tortoiseshell and coral are refused outright; wildlife products of unknown origin are returned.",
            "No false claims; second-hand goods are never sold as new, refurbishment and repairs must be declared, and defects are never hidden.",
            "Pass/fail: refusal lists and review records are archived; anything on a red line stops first and is reviewed after.",
        ]),
    ],
}
