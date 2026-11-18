# EVA Stage 6c - Site Search (fix for "search X on youtube")

## The problem
EVA had one search tool (`web_search`) that opens Google. The Planner put
"on youtube" inside the Google query. The tool for searching *inside* a site did not exist.

## What this zip adds
| File | What it is |
|------|-----------|
| `EVA/eva/capabilities/site_search.py` | NEW. Site list, English/Hinglish/Hindi matcher, URL builder, `run_site_search()` |
| `EVA/tests/test_site_search.py` | NEW. 13 offline tests (all pass) |

No existing file is overwritten. Standard library only, nothing to pip install.

## Steps for AGY

Extract this zip inside `EVA_v1` next to `EVA` (same as earlier stages), then copy the two
files above into `EVA`. Then make 3 small edits:

### 1. Register the capability
Register `site_search` in the Capability System the same way `open_url` and `web_search`
are registered. It takes two arguments: `site` (site key) and `query`.
Call `run_site_search(site, query)` and map the returned dict to the existing outcome type:
`"SUCCESS"` -> SUCCESS, `"FAILED"` -> FAILED. `message` is what EVA speaks.
Match the existing capability signature/base class in the repo. Only the thin wrapper
should differ.

### 2. Add the fast path in Core (before Planner/Brain)
At the point where Core tries local deterministic matches (before the LLM/Planner fallback):

```python
from eva.capabilities.site_search import parse_site_search

hit = parse_site_search(request.text)   # use whatever field holds the cleaned user text
if hit:
    site, query = hit
    # execute the site_search capability with site=site, query=query
```

This has to run BEFORE the generic `web_search` match. Otherwise "search ... on youtube"
is caught by the plain-search rule first and the bug stays.

### 3. Teach the Planner about it
Add to the Planner system prompt, and add `site_search` to its list of allowed actions:

```
You have a tool: site_search(site, query).
Available sites: {site_list_for_prompt()}
RULES:
- If the user names a site (YouTube, Maps, Amazon, Wikipedia, Spotify, ...),
  use site_search with that site. NEVER put the site name inside a web_search query.
- web_search is only for general Google searches when no site is named.
Examples:
  "search marathi songs on youtube"  -> site_search(site="youtube", query="marathi songs")
  "youtube pe arijit singh ke gaane dhundo" -> site_search(site="youtube", query="arijit singh gaane")
  "amazon par headphones dhundo" -> site_search(site="amazon", query="headphones")
  "what is machine learning" -> web_search(query="what is machine learning")
```
Import `site_list_for_prompt` from `site_search.py` so the prompt always matches the site list.
Keep the Planner's output format exactly as it is now; only add this tool to the allowed list.
In multi-step plans, `site_search` is a normal step (e.g. step 1 site_search, step 2 something else).

## Tests
From the `EVA` folder:
```
python -m unittest tests.test_site_search
```
Expected: `Ran 13 tests ... OK`. Then run the old 19 tests too, nothing should break.

## Manual voice checks (do all 5)
1. "EVA, search marathi songs on youtube" -> YouTube results page opens (not Google)
2. Hindi: "यूट्यूब पर मराठी गाने खोजो" -> same
3. Hinglish: "youtube pe arijit singh ke gaane dhundo" -> YouTube results
4. "search machine learning" (no site) -> normal Google search still works
5. "open youtube" -> still just opens YouTube, no search

## Limits (on purpose)
- It opens the search results page. It does not auto-play the first video.
  (Auto-play needs the YouTube API or browser automation, which breaks v1's reliability rule.)
- To add a new site, add one line to `SITES` and its names to `SITE_ALIASES`.
