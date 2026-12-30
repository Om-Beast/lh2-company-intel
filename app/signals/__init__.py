"""Signal collectors. Each one returns a SignalResult and never raises.

Signal ids shown to the LLM are fixed, so every claim in a verdict can be traced back:
    S1 homepage   (browser)   S2 careers  (browser + public ATS API)
    S3 knowledge  (Wikipedia + Wikidata)  S4 news (Google News RSS)
    S5 hn         (Hacker News)           S6 github (GitHub API)
"""

SIGNAL_IDS = {
    "homepage": "S1",
    "careers": "S2",
    "knowledge": "S3",
    "news": "S4",
    "hn": "S5",
    "github": "S6",
}
