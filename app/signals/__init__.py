"""Signal collectors. Each returns a SignalResult and never raises.

The ids are fixed, so every claim in a verdict can be traced back:
    S1 homepage   (browser)               S2 careers    (browser + public job board APIs)
    S3 knowledge  (Wikipedia, Wikidata)   S4 policy     (browser: the company's own terms and privacy policy)
    S5 hn         (Hacker News)           S6 github     (GitHub API)
"""

SIGNAL_IDS = {"homepage": "S1", "careers": "S2", "knowledge": "S3", "policy": "S4", "hn": "S5", "github": "S6"}
