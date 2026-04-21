# Design System — Ochtend Briefing

## Product Context
- **What this is:** A personal Dutch morning intelligence briefing app — news, Ukraine facts, Orthodox saints, curated by AI.
- **Who it's for:** One reader (the developer). No subscriber acquisition, no marketing chrome.
- **Space/industry:** Foreign policy / geopolitics briefing
- **Project type:** Personal web app / daily ritual tool

## Aesthetic Direction
- **Direction:** Intelligence Product — typographic hierarchy does all the work. Ink on paper. Feels like a policy memo, not a news homepage.
- **Decoration level:** Minimal — warmth comes from the paper background, not graphic elements.
- **Mood:** The first thing you see at 7am should clear your head, not impress anyone. Dense, authoritative, calm. Like a classified briefing printed on warm stock.
- **Key insight:** Every morning briefing product is designed for strangers (subscriber acquisition, advertiser credibility). This one has one reader. Strip the marketing chrome. Optimize for information intake.

## Typography
- **Display/Headers:** Fraunces (variable optical serif) — distinctive without being loud. Different optical sizes for hero vs. story headings. `font-variation-settings: 'opsz' 72` for large, `'opsz' 18` for body-level headings.
- **Body:** Source Serif 4 — designed for screen reading of continuous text. More refined than Georgia, better at small sizes.
- **Meta/UI/Labels/Buttons:** IBM Plex Mono — timestamps, source names, category labels, button text. Gives a data terminal / classified document feel. This is the deliberate risk.
- **Loading:** Google Fonts CDN
  ```
  https://fonts.googleapis.com/css2?family=Fraunces:ital,opsz,wght@0,9..144,300..900;1,9..144,300..900&family=Source+Serif+4:ital,opsz,wght@0,8..60,200..900;1,8..60,200..900&family=IBM+Plex+Mono:wght@400;500;600&display=swap
  ```
- **Scale:**
  - Hero headline: 22px Fraunces 700, opsz 72, lh 1.25
  - Story headline: 15px Fraunces 600, opsz 18, lh 1.35
  - Extras headline: 14px Fraunces 600, opsz 18, lh 1.3
  - Body: 15px Source Serif 4, lh 1.55
  - Body small: 13px Source Serif 4, lh 1.55
  - Intro italic: 14px Source Serif 4 italic, lh 1.6
  - Meta label: 10px IBM Plex Mono, uppercase, letter-spacing 1px
  - Category tag: 9px IBM Plex Mono 600, uppercase, letter-spacing 1.2px
  - Topbar title: 11px IBM Plex Mono 600, uppercase, letter-spacing 2px

## Color
- **Approach:** Restrained — accent color is rare and meaningful
- **Background:** `#f0ebe1` — warm cream, slightly darker than default white, easy on eyes at 7am
- **Surface (cards):** `#ffffff`
- **Ink:** `#1a1a1a`
- **Ink muted:** `#6b6b6b`
- **Border:** `#ddd8ce`
- **Border faint:** `#ebe6dc`
- **Navy (topbar):** `#14243a` — deep blue-black, warmer than pure black, foreign policy identity
- **Gold (topbar accent):** `#c49b1c` — refined gold, not the sharp `#ffd700`
- **Ukraine blue:** `#0057b7` — primary accent, thematically correct
- **Nederland red:** `#ae1c28`
- **Buitenland:** `#2c3e50`
- **Economie:** `#5d3a1a`
- **Fact green:** `#1a6b3c`, bg `#f0faf4`, border `#a8d8b8`
- **Saint amber:** `#8b5a2b`, bg `#fdf8f0`, border `#d4b896`
- **Semantic:** success `#1a6b3c`, error `#ae1c28`, warning `#c49b1c`

## Spacing
- **Base unit:** 8px
- **Density:** Compact — public editorial is loose for casual reading; this is for focused extraction
- **Scale:** 4 / 8 / 12 / 16 / 20 / 24 / 32 / 40 / 48px

## Layout
- **Approach:** Grid-disciplined, left-aligned
- **Max content width:** 720px (narrower than public editorial — briefings are dense)
- **Border radius:** sm:2px, md:4px, lg:6px (restrained — signals seriousness)
- **Topbar height:** 44px sticky

## Motion
- **Approach:** None. Briefings don't animate.
- **Exception:** The existing CSS spinner for the fetch loading state is acceptable (functional, not decorative).

## Decisions Log
| Date | Decision | Rationale |
|------|----------|-----------|
| 2026-04-21 | IBM Plex Mono for all UI/meta text | Creates "intelligence product" feel, differentiates from standard editorial sans. Deliberate risk. |
| 2026-04-21 | Deep navy topbar `#14243a` | Warmer than black, references foreign policy/naval identity. Pairs with gold accent. |
| 2026-04-21 | Compact density (15px body, tight lh) | Single reader optimizing for information extraction, not casual browsing. |
| 2026-04-21 | Max width 720px | Narrower than the 860px default — briefings are not landing pages. |
| 2026-04-21 | Fraunces display font | Variable optical serif, distinctive at large sizes, not overused in the editorial space. |
| 2026-04-21 | Source Serif 4 body | Designed for screen reading, superior to Georgia for long-form, good optical pairing with Fraunces. |
