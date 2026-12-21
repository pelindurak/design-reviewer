# Design Reviewer website

A static site that shows off the Design Reviewer agent and lets anyone try a simulated chat without logging in to ASI:One.

- `index.html`: main page (capabilities, sample review, checklist, Fetch.ai stack).
- `demo.html`: simulated ASI:One-style chat. Pick a sample screenshot, get a review, ask follow-ups, save brand rules and export, with slides from the PDF shown in the chat in the brand's colors and fonts.

The demo is clearly labeled as simulated. Its replies are pre-written in the real agent's format, and nothing leaves the browser. Every page links to the real agent on Agentverse.

## Run it

No build step. Open `index.html` in a browser, or serve the folder:

```
python -m http.server 8000
```

## Host it

Any static host works. With Vercel, create a **new** project for this folder (the existing `design-reviewer` project's root is `export-service`, so don't deploy from there):

```
cd website
vercel deploy --prod
```

## Edit the demo content

All reviews and replies live in `_build/content.py`. After editing, regenerate the data file and sample exports from the repo root:

```
python website/_build/content.py website
export-service/.venv/Scripts/python website/_build/exports.py website   # the real renderer; needs network for the brand fonts and pypdfium2
```

## Files

- `css/style.css`, `css/demo.css`: styles (Inter, navy/violet/teal with an orange accent, taken from the agent's banner)
- `js/common.js`: markdown renderer
- `js/demo.js`: the simulated chat
- `js/data.js`: generated from `_build/content.py`
- `assets/samples/`: sample screenshots (from `tests/mockups`)
- `assets/exports/`: sample PDF action lists, coding-agent zips and slide images
