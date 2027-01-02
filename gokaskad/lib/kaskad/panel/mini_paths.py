"""Static Mini App documents and assets. Shared by Python routes and the nginx vhost.

Keep the pattern compatible with PCRE, including inside a quoted nginx string.
Neither the signed login nor a panel API URL belongs to the asset rate limit.
"""

ROOT = "/p/k3-ai/"
BASE = ROOT + "panel/"
SHELL = ROOT + r"(?:app[.](?:js|css)|ai-(?:dictation|mic-worklet)[.]js)?"
PANEL = BASE + (
    r"(?:(?!dev-mock|.*[.][.])(?:static/apps/[A-Za-z0-9_.-]+[.]png|fonts/[A-Za-z0-9_.-]+[.]woff2|"
    r"pages/[A-Za-z0-9_.-]+[.]js|[A-Za-z0-9_-][A-Za-z0-9_.-]*[.](?:css|js|png|svg|ico)))?"
)
STATIC = "^(?:" + SHELL + "|" + PANEL + ")$"
