"""Render every test document with LibSimpleHTMLMarkdown and check the output.

    python tests/run_tests.py           run every check
    python tests/run_tests.py --update  rewrite tests/golden/ from the current output, then run the checks

Needs Python 3.8+ and lupa (pip install lupa), which bundles Lua 5.1, the Lua version WoW runs.

The documents are the Showcase.lua cases, the Demo.lua text, tests/probes.py, and tests/fixtures/*.md
(real AddOn news pages). Every one is checked for:
  * markup SimpleHTML can't parse, which makes it show the whole document as raw text
    (not well-formed XML, or an entity other than &amp; &lt; &gt; &quot;);
  * a block (p, h1-h3, img, hr) inside a p or heading, which SimpleHTML can't lay out;
  * a tag SimpleHTML doesn't know that the source didn't contain (SimpleHTML hides those).
Each output is also compared with its golden file in tests/golden/, so any change to the rendering
shows up as a diff to review. ASSERTIONS and the state checks below pin down specific behavior, and
tests/spec_emphasis.py holds the CommonMark spec's emphasis examples.
"""
import os
import re
import sys
import xml.etree.ElementTree as ET

try:
    from lupa import lua51
except ImportError:
    sys.exit("lupa is missing: pip install lupa")

TESTS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TESTS)
GOLDEN = os.path.join(TESTS, "golden")
sys.path.insert(0, TESTS)
from probes import PROBES  # noqa: E402
from spec_emphasis import EXAMPLES as SPEC_EMPHASIS  # noqa: E402

KNOWN_TAGS = {"html", "body", "h1", "h2", "h3", "p", "br", "img", "a", "hr"}

# the default config's spacers and bars, for the assertions
NBSP = "|TInterface\\Store\\ServicesAtlas:0:0.175:0:0:1024:1024:1023:1024:1023:1024|t"


def bar(rgb):
    """The bar that starts each line of a quote (or an alert, in its kind's color)."""
    return ("|TInterface\\Buttons\\WHITE8X8:0:0.15:0:0:8:8:0:8:0:8:%s|t"
            "|TInterface\\Store\\ServicesAtlas:0:0.5:0:0:1024:1024:1023:1024:1023:1024|t" % rgb)


QBAR = bar("110:110:110")
FLOW_BLOCKS = {"p", "h1", "h2", "h3"}
BLOCKS = FLOW_BLOCKS | {"img", "hr"}


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


def load_lua():
    lua = lua51.LuaRuntime(unpack_returned_tuples=True)
    lua.execute("strmatch = string.match; strfind = string.find")  # WoW globals LibStub uses
    lua.execute(read(ROOT, "LibStub", "LibStub.lua"))
    lua.execute(read(ROOT, "LibSimpleHTMLMarkdown.lua"))
    # a render error raises, instead of becoming the plain text fallback players would see
    lua.execute('LibStub("LibSimpleHTMLMarkdown-1.0").raise_errors = true')
    lua.execute(read(ROOT, "Showcase.lua"))  # stops after its cases, since CreateFrame is nil
    lua.execute(MEASURE)
    return lua


# Stands in for the game's text measuring, so tables with a table_font have aligned columns: every
# character is half the font's size wide, and a texture or atlas is as wide as it says.
MEASURE = r"""
    GameFontHighlight = { GetFont = function() return "Fonts/TEST.TTF", 12, "" end }
    MEASURED = 0
    LibStub("LibSimpleHTMLMarkdown-1.0").measure_text = function(text, file, size, flags, scale)
        MEASURED = MEASURED + 1
        local width = 0
        local function icon(h, w)
            h, w = tonumber(h) or 0, tonumber(w) or 0
            if h == 0 then width = width + size * (w == 0 and 1 or w) else width = width + (w == 0 and h or w) end
            return ""
        end
        text = text:gsub("|T[^|:]*:?([%d.]*):?([%d.]*)[^|]*|t", icon):gsub("|A[^|:]*:?([%d.]*):?([%d.]*)[^|]*|a", icon)
        text = text:gsub("|H[^|]*|h", ""):gsub("|h", ""):gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""):gsub("||", "!")
        for _ in text:gmatch("[^\128-\191]") do width = width + size / 2 end
        return width
    end
"""


def lua_list(table):
    return [table[i] for i in range(1, len(table) + 1)] if table is not None else []


def documents(lua):
    """(group, name, markdown, options) for every document to render."""
    docs = []
    for s, section in enumerate(lua_list(lua.globals().LibSimpleHTMLMarkdownShowcase), 1):
        for c, case in enumerate(lua_list(section.cases), 1):
            name = "%02d-%02d-%s" % (s, c, re.sub(r"[^a-z0-9]+", "-", case.name.lower()).strip("-"))
            docs.append(("showcase", name, case.md, case.options))
    # the text assigned to "local text"; a comment above it shows the [====[ ]====] syntax
    demo = re.search(r"local text = \[(=+)\[\n?(.*?)\]\1\]", read(ROOT, "Demo.lua"), re.S).group(2)
    docs.append(("demo", "demo", demo, None))
    for name, md in PROBES:
        docs.append(("probes", name, md, None))
    for file in sorted(os.listdir(os.path.join(TESTS, "fixtures"))):
        if file.endswith(".md"):
            docs.append(("fixtures", file[:-3], read(TESTS, "fixtures", file), None))
    return docs


def problems(html, source):
    if html.startswith("ERROR"):
        return [html]
    out = []
    if not (html.startswith("<html><body>") and html.endswith("</body></html>")):
        out.append("not wrapped in <html><body>")
    bad = sorted(set(re.findall(r"&(?!amp;|lt;|gt;|quot;)[#\w]*;?", html)))
    if bad:
        out.append("entities SimpleHTML can't parse: " + " ".join(bad[:8]))
    try:
        root = ET.fromstring(re.sub(r"&(?!amp;|lt;|gt;|quot;)", "&amp;", html))
    except ET.ParseError as e:
        return out + ["not well-formed: %s" % e]
    for el in root.iter():
        tag = el.tag.lower()
        if tag not in KNOWN_TAGS and not re.search(r"<\s*" + re.escape(tag) + r"\b", source, re.I):
            out.append("unknown tag <%s> the source doesn't contain" % el.tag)
        if tag in FLOW_BLOCKS:
            for d in el.iter():
                if d is not el and d.tag.lower() in BLOCKS:
                    out.append("<%s> inside <%s>" % (d.tag, el.tag))
    return sorted(set(out))


# (markdown, strings the output must contain, strings it must not contain)
ASSERTIONS = [
    # a stray inline close is dropped and an unclosed one is closed; void tags are self-closed
    ("a </a> b", [], ["</a>"]),
    ('<a href="x">open', ['<a href="x">open</a></p>'], []),
    ("a<br>b", ["a<br />b"], ["<br>"]),
    ("<p>raw <b>bold</p>", ["<p>raw <b>bold</b></p>"], []),
    # blockquote lines join with whitespace, and blank quote lines don't add quote marks
    ("> one\n> two", ["one\ntwo"], ["onetwo"]),
    ("> one\n>\n> two", [], ['<br />"']),
    # _ inside a word is literal; * still works inside a word
    ("snake_case_name", ["snake_case_name"], ["|cff00dd00"]),
    ("a*b*c", ["a|cff00dd00b|rc"], []),
    # ATX headings need a space after the #s
    ("#hashtag", ["<p>#hashtag</p>"], ["<h1>"]),
    ("# C#", ["<h1>C#</h1>"], []),
    # | in code is doubled so it can't start a WoW escape sequence
    ("`|cffff0000x`", ["||cffff0000x"], []),
    ("```\n|T\n```", ["||T"], []),
    # a one-character strong span
    ("**3**", ["|cff00dddd3|r"], []),
    # strikethrough
    ("~~gone~~", ["|cff808080gone|r"], ["~~"]),
    ("~~ spaced ~~", ["~~ spaced ~~"], []),
    ("\\~\\~kept\\~\\~", ["~~kept~~"], []),
    # task lists
    ("- [ ] open\n- [x] done", ["UI-CheckBox-Up", "ReadyCheck-Ready"], ["[ ]", "[x]"]),
    # nested lists: each level indented one more list_indent, every item on its own line
    ("- a\n  - b\n    - c\n- d", ["0:1.5:0:0"], ["- c", "- b"]),
    ("1. one\n   more\n2. two", [" 1.", " 2."], []),
    # tables
    ("| a | b |\n|---|---|\n| 1 | 2 |", ["|cff00dddda|r", "1  |cff808080|||r  2"], ["|---|"]),
    ("| a |\n|:-:|\n| 1 |", ['<p align="center">'], []),
    ("| `x|y` | z \\| w |\n|---|---|", ["x||y", "z || w"], []),
    # bare urls
    ("see https://example.org/a_(b).", ['<a href="https://example.org/a_(b)">https://example.org/a_(b)</a>.'], []),
    ("www.example.org", ['<a href="http://www.example.org">www.example.org</a>'], []),
    ("[https://x.example](https://y.example)", ['<a href="https://y.example">https://x.example</a>'],
     ['href="https://x.example"']),
    ("<https://q.example>", ['<a href="https://q.example">https://q.example</a>'], ["<a href=\"https://q.example\"><a"]),
    ('<a href="https://r.example">text</a>', ['<a href="https://r.example">text</a>'], []),
    ("`https://code.example`", [], ["<a"]),
    # footnotes: numbered in order of first reference, listed at the end; unknown ones stay as typed
    ("b[^two] a[^one] b[^two] [^none]\n\n[^one]: First.\n[^two]: Second,\n  continued.",
     ["b|cff00dddd[1]|r a|cff00dddd[2]|r b|cff00dddd[1]|r [^none]", "<hr />",
      "[1]|r|TInterface\\Store\\ServicesAtlas:0:0.25:0:0:1024:1024:1023:1024:1023:1024|t Second,\ncontinued."],
     ["[^one]:", "First.</p>\n<p>|cff00dddd[1]"]),
    ("```\n[^1]\n```\n\n[^1]: note", ["[^1]"], ["<hr />"]),
    # link urls keep balanced parentheses; shortcut and collapsed references resolve
    ("[w](https://x.example/A_(b))", ['href="https://x.example/A_(b)"'], []),
    ("[w](<https://x.example/a b> \"title\")", ['href="https://x.example/a b"'], ["title"]),
    ("[id] and [id][] and [x][id]\n\n[id]: https://id.example",
     ['<a href="https://id.example">id</a> and <a href="https://id.example">id</a> and <a href="https://id.example">x</a>'], []),
    ("[not a link]", ["[not a link]"], ["<a"]),
    ("![i][] ![i]\n\n[i]: Interface\\\\ICONS\\\\X", ['<img src="Interface\\ICONS\\X" />'], ["!<a", "\\\\"]),
    # ~~~ and longer fences; a fence closes only with the same character, at least as long
    ("~~~\n<b>x</b>\n~~~", ["&lt;b&gt;x&lt;/b&gt;"], ["~~~"]),
    ("````\n```\ninner\n```\n````", ["```\n<br />inner\n<br />```"], []),
    ("~~~\n```\nstill code\n~~~\nafter", ["```", "<p>after</p>"], []),
    # a backslash at the end of a line breaks it
    ("one\\\ntwo", ["one<br/>\ntwo"], ["\\"]),
    # a bullet list, or one starting at 1, can start right after a paragraph line
    ("Text\n- a\n- b", ["<p>Text</p>", "|t *|T"], ["- a"]),
    ("The answer is\n42. Not a list.", ["42. Not a list."], [" 42."]),
    # a rule indented under a list item stays in the list; an unindented one ends it
    ("- a\n\n  ***\n\n- b", ["<hr />"], []),
    ("- a\n- b\n---\n\nafter", ["<hr />", "<p>after</p>"], ["<h2>"]),
    # a setext heading takes every line of its paragraph
    ("one\ntwo\n===", ["<h1>one\ntwo</h1>"], ["<p>one"]),
    # blockquotes: one left-aligned block with a bar starting each line, without quote marks or rules
    ("> one\n> two", ["<p>|cffc0c0c0" + QBAR + "one\ntwo|r</p>"], ['align="center"', '"', "<hr"]),
    # code, a heading, and a nested quote stay inside the one quote block; a nested quote's lines
    # get the outer bar and their own
    (">     code", [QBAR + "|cff66bbbbcode"], []),
    ("> # Head\n> text", [QBAR + "|cff00ddddHead|r<br />" + QBAR], ["<h1>"]),
    ("> outer\n>> inner", ["<br />" + QBAR + "|cffa8a8a8" + QBAR + "inner|r"], []),
    # a list in a quote leaves no line with only a bar on it
    ("> - a\n> - b\n>\n> after", [QBAR + "\n\n\nafter"], [QBAR + "<br />", QBAR + "\n\n<br />"]),
    # letter and Roman numeral lists need two or more items in sequence
    ("A. Lincoln was president.", ["<p>A. Lincoln was president.</p>"], []),
    ("I. M. Pei was an architect.", ["<p>I. M. Pei was an architect.</p>"], []),
    ("a) one\nb) two", [" a)", " b)"], []),
    ("h. eight\ni. nine", [" h.", " i."], []),
    ("iv. four\nv. five", [" iv.", " v."], []),
    # ordered items keep the delimiter typed
    ("1) one\n2) two", [" 1)", " 2)"], [" 1."]),
    # heading anchors: {#id} isn't shown; #id links pass through
    ("## Setup {#setup}\n\n[jump](#setup)", ["<h2>Setup</h2>", '<a href="#setup">jump</a>'], ["{#"]),
    ("Text {#not-a-heading}", ["{#not-a-heading}"], []),
    # GitHub alerts; an unknown kind stays a blockquote
    ("> [!WARNING]\n> Careful.",
     ["<p>" + bar("210:153:34") + "|TInterface\\DialogFrame\\UI-Dialog-Icon-AlertNew:0|t |cffd29922Warning|r<br />" +
      bar("210:153:34") + "Careful.</p>"], ["[!WARNING]", QBAR]),
    ("> [!bogus]\n> x", [QBAR + "[!bogus]"], []),
    # a blank line ends a quote, so each alert is its own block; a > line alone continues one
    ("> [!NOTE]\n> a\n\n> [!TIP]\n> b",
     ["|cff4493f8Note|r<br />" + bar("68:147:248") + "a</p>", "|cff3fb950Tip|r<br />" + bar("63:185:80") + "b</p>"],
     ["[!TIP]"]),
    ("> one\n\n> two", [QBAR + "one|r</p>", QBAR + "two|r</p>"], []),
    ("> one\n>\n> two", ["one<br />" + QBAR + NBSP + "<br />" + QBAR + "two|r</p>"], []),
    # definition lists; a ": " line without a term is text
    ("Term\n: One\n: Two", ["|cff00ddddTerm|r<br />", "|tOne<br />", "|tTwo<br />"], ["<p>: "]),
    (": alone", ["<p>: alone</p>"], []),
    # highlight, superscript and subscript
    ("==hi==", ["|cffffff66hi|r"], ["=="]),
    ("a == b == c", ["a == b == c"], []),
    ("x^2^ H~2~O x^(n+1)^", ["x²", "H₂O", "x⁽ⁿ⁺¹⁾"], ["^", "~"]),
    ("4^th^", ["4|cffb0b0b0th|r"], []),
    ("\\^x\\^ \\==y\\==", ["^x^", "==y=="], ["|cff"]),
    ("~~strike~~ and ~sub~", ["|cff808080strike|r", "|cffb0b0b0sub|r"], []),
    # atlases are inline |A escapes, not <img> blocks
    ("a ![](atlas:groupfinder-icon-role-large-tank) b ![](atlas:x 16x20)",
     ["a |A:groupfinder-icon-role-large-tank:0:0|a b |A:x:20:16|a"], ["<img"]),
    ("![t][a]\n\n[a]: atlas:x", ["|A:x:0:0|a"], ["<img"]),
    # shortcodes; unknown ones, times, and escaped ones stay as typed
    (":check: :gold: :nope: 10:30:45 \\:check:",
     ["ReadyCheck-Ready:0|t", "UI-GoldIcon:0|t", ":nope:", "10:30:45", " :check:"], []),
    ("`:check:`", [":check:"], ["ReadyCheck"]),
    # game links are ordinary links
    ("[Fireball](spell:133)", ['<a href="spell:133">Fireball</a>'], []),
    # a game icon is shown in the line (outside the game, the question mark icon)
    ("a ![](spell:133) b ![](item:6948 20x20)",
     ["a |TInterface\\ICONS\\INV_Misc_QuestionMark:0:0|t b |TInterface\\ICONS\\INV_Misc_QuestionMark:20:20|t"], ["<img"]),
    ("![](quest:5)", ['<img src="quest:5" />'], []),
    # a texture marked inline is shown in the line; one that isn't is a block
    ("a ![](Interface\\\\ICONS\\\\X 16x16 inline) b", ["a |TInterface\\ICONS\\X:16:16|t b"], ["<img"]),
    ("a ![](Interface\\\\ICONS\\\\X inline) b", ["a |TInterface\\ICONS\\X:0:0|t b"], []),
    ("![](Interface\\\\ICONS\\\\X 16x16)", ['<img src="Interface\\ICONS\\X" width="16" height="16" />'], ["|T"]),
    ("![i][r]\n\n[r]: item:6948", ["|TInterface\\ICONS\\INV_Misc_QuestionMark:0:0|t"], ["<img"]),
    # a loose item's later paragraphs start one list_indent in per level; nested lists keep their own
    ("- a\n\n  more", ["<br />\n\n|TInterface\\Store\\ServicesAtlas:0:1.5:0:0:1024:1024:1023:1024:1023:1024|tmore"], []),
    ("- a\n\n  - b\n\n    more b",
     ["|TInterface\\Store\\ServicesAtlas:0:1.5:0:0:1024:1024:1023:1024:1023:1024|t" * 2 + "more b"],
     ["|TInterface\\Store\\ServicesAtlas:0:1.5:0:0:1024:1024:1023:1024:1023:1024|t" * 3]),
    # h4-h6 are body-sized lines: h4 in the strong color, h5 in strong_em's, h6 muted
    ("#### Four {#four}\n##### Five\n###### Six",
     ["<p>|cff00ddddFour|r</p>", "<p>|cff80ffd0Five|r</p>", "<p>|cff9d9d9dSix|r</p>"], ["<h3>", "{#"]),
    ("### Three", ["<h3>Three</h3>"], []),
    # ***both*** has a color of its own
    ("***both*** ___too___", ["|cff80ffd0both|r |cff80ffd0too|r"], ["|cff00dddd"]),
    ("**strong *em* inside**", ["|cff00ddddstrong |cff00dd00em|r inside|r"], []),
    # an em right around a strong (or the reverse) is "both" however it's typed, but not around more
    ("**_a_** _**b**_ *__c__* __*d*__", ["|cff80ffd0a|r |cff80ffd0b|r |cff80ffd0c|r |cff80ffd0d|r"], ["|cff00dd"]),
    ("***a** b*", ["|cff00dd00|cff00dddda|r b|r"], ["|cff80ffd0"]),
    # emphasis follows CommonMark's rules: a closing run can't follow a space, an unmatched * stays
    # outside, and emphasis nests
    ("**foo bar **", ["<p>**foo bar **</p>"], []),
    ("**foo*", ["<p>*|cff00dd00foo|r</p>"], []),
    ("*(*foo*)*", ["|cff00dd00(|cff00dd00foo|r)|r"], []),
    ("5*3*2 _foo_bar_ __a__b", ["5|cff00dd003|r2 |cff00dd00foo_bar|r __a__b"], []),
    # next to a * or _, a code span, a link, a footnote reference, or a shortcode counts as the
    # punctuation it starts and ends with in the source
    ("**Important!**[^1]\n\n[^1]: n", ["<p>|cff00ddddImportant!|r|cff00dddd[1]|r</p>"], []),
    ("*(see above)*[link](u) **Q:**<https://a.example>",
     ['|cff00dd00(see above)|r<a href="u">link</a> |cff00ddddQ:|r<a href="https://a.example">'], []),
    ("**Fixed:**`foo` and `code`**(bold)**", ["|cff00ddddFixed:|r|cff66bbbbfoo|r and |cff66bbbbcode|r|cff00dddd(bold)|r"], []),
    ("**Done!**:check: and :check:**(done)**", ["|cff00ddddDone!|r|TInterface", "Ready:0|t|cff00dddd(done)|r"], []),
    ("_see_[link](u) and `code`_em_", ['|cff00dd00see|r<a href="u">link</a> and |cff66bbbbcode|r|cff00dd00em|r'], []),
    ("*`c`* **[l](u)** _:check:_ __![](atlas:x)__",
     ["|cff00dd00|cff66bbbbc|r|r", '|cff00dddd<a href="u">l</a>|r', "|cff00dd00|TInterface\\RaidFrame\\ReadyCheck-Ready:0|t|r",
      "|cff00dddd|A:x:0:0|a|r"], []),
    # so, as in CommonMark, a run between a letter and one of them doesn't open or close
    ("a*`b`* x*[l](u)*", ['<p>a*|cff66bbbbb|r* x*<a href="u">l</a>*</p>'], []),
    # a bare url counts as its own first and last characters
    ("**x**https://a.example/ **(x)**https://a.example",
     ['|cff00ddddx|r<a href="https://a.example/">', '**(x)**<a href="https://a.example">'], []),
    # an escaped character counts as punctuation, and is never a delimiter itself
    ("\\*not em\\* *a\\** a\\*_b_", ["*not em* |cff00dd00a*|r a*|cff00dd00b|r"], []),
    # emphasis doesn't cross into or out of a link's text
    ("*a [b*](u)", ['<p>*a <a href="u">b*</a></p>'], []),
    ("[*c](u)*", ['<p><a href="u">*c</a>*</p>'], []),
    ("[snake_case and *em*](u) [r_1][]\n\n[r_1]: u", ['<a href="u">snake_case and |cff00dd00em|r</a>', '<a href="u">r_1</a>'], []),
    # Unicode spaces and punctuation count as such; other characters are letters
    ("*\u00a0a\u00a0* \u2014*b*\u2014 a\u2014*b* \u00e9_e_ _\u00e9_", ["*\u00a0a\u00a0* \u2014|cff00dd00b|r\u2014 a\u2014|cff00dd00b|r \u00e9_e_ |cff00dd00\u00e9|r"], []),
    # emphasis around and inside the other inline markers
    ("*~~a~~* ~~*b*~~ ==**c**== **x^2^**", ["|cff00dd00|cff808080a|r|r |cff808080|cff00dd00b|r|r |cffffff66|cff00ddddc|r|r |cff00ddddx\u00b2|r"], []),
    # emphasis inside ^ ^ and ~ ~ keeps the glyphs
    ("x^**2**^ H~*2*~O **x^2^** ^*ab*^", ["x|cff00dddd\u00b2|r H|cff00dd00\u2082|rO |cff00ddddx\u00b2|r |cffb0b0b0|cff00dd00ab|r|r"], []),
    ("x^2^_em_ H~2~__O__", ["x\u00b2|cff00dd00em|r H\u2082|cff00ddddO|r"], []),
    ("~~_a_~~ ==__b__== *~~c~~*d", ["|cff808080|cff00dd00a|r|r |cffffff66|cff00ddddb|r|r *|cff808080c|r*d"], []),
    # emphasis doesn't start inside a raw html element and end outside it, or the reverse
    ('<a href="u">*t</a>* x', ['<p><a href="u">*t</a>* x</p>'], []),
    ("*a <b>x* y</b> *z*", ["<p>*a <b>x* y</b> |cff00dd00z|r</p>"], []),
    ("*a <b>x</b><br/> c* <b>*y*</b>", ["|cff00dd00a <b>x</b><br/> c|r <b>|cff00dd00y|r</b>"], []),
    # a link's text is between the punctuation [ and ]
    ("[**.*](u)b [*a*](u) [__b__][r]\n\n[r]: u",
     ['<a href="u">**.*</a>b <a href="u">|cff00dd00a|r</a> <a href="u">|cff00ddddb|r</a>'], []),
    # every Unicode punctuation mark and symbol counts as punctuation, including emoji
    ("\u2122_foo_ a*\U0001F600* \u3002*b*\u3002 \u2116__c__", ["\u2122|cff00dd00foo|r a*\U0001F600* \u3002|cff00dd00b|r\u3002 \u2116|cff00ddddc|r"], []),
    # a | that doesn't start a UI escape sequence is shown as one, so it can't join what follows it
    ("|`code` |*em* a | b \\| c |x", ["<p>|||cff66bbbbcode|r |||cff00dd00em|r a || b || c ||x</p>"], []),
    ("|T no end\n|t |a |k |w |H |K |8 |cff00 |cn:", ["<p>||T no end\n||t ||a ||k ||w ||H ||K ||8 ||cff00 ||cn:</p>"], []),
    # the sequences the game knows, and ||, are passed on
    ("|cffff8000o|r |CFFFF8000o|R |cnGREEN_FONT_COLOR:g|r |TInterface/X:0|t |A:x:0:0|a |Hitem:1|h[x]|h |Kq1|k |Wa b|w a|nb |4x:y; ||",
     ["<p>|cffff8000o|r |CFFFF8000o|R |cnGREEN_FONT_COLOR:g|r |TInterface/X:0|t |A:x:0:0|a |Hitem:1|h[x]|h |Kq1|k |Wa b|w a|nb |4x:y; ||</p>"], []),
    # every form on https://warcraft.wiki.gg/wiki/UI_escape_sequences and /wiki/Hyperlinks
    ("|cnIQ4:epic|r a|1b;c; |2 d |3-1(e) 2 |4f:g:h; |5 i |5^ j^ |6 K 3 |7l:x:m; |Hunit:1|hYoung Wolf|h |Hplayer:K-A:8:PARTY:|h[|cfffefefeK|r]|h",
     ["<p>|cnIQ4:epic|r a|1b;c; |2 d |3-1(e) 2 |4f:g:h; |5 i |5^ j^ |6 K 3 |7l:x:m; |Hunit:1|hYoung Wolf|h |Hplayer:K-A:8:PARTY:|h[|cfffefefeK|r]|h</p>"], []),
    # nothing in a UI escape sequence is Markdown; the text a link shows, and what's after ||, is
    ("|Hurl:https://a.example/:x:|h[*t*]|h |TInterface/~a~/^b^:0|t", ["<p>|Hurl:https://a.example/:x:|h[|cff00dd00t|r]|h |TInterface/~a~/^b^:0|t</p>"], []),
    ("|cffff0000_red_|r", ["|cffff0000|cff00dd00red|r|r"], []),
    # a color code has no width: emphasis around it is decided by the characters on its other side
    ("text**|cffff0000red|r** **|cffff0000red|r**text a**|r |cffff0000b**",
     ["text|cff00dddd|cffff0000red|r|r |cff00dddd|cffff0000red|r|rtext a**|r |cffff0000b**"], []),
    # |n is a line break, so whitespace
    ("a*|nb*", ["<p>a*|nb*</p>"], []),
    # a quote's | are read after its blocks are: a table, code, and a color code shown as code
    ("> | a | b |\n> |---|---|\n> | c | d |", ["|cff00dddda|r  |cff808080|||r  |cff00ddddb|r", "c  |cff808080|||r  d"], ["|| a", "---"]),
    ("> Use `a|b` and `|cffff0000red|r` here, a | b \\| c",
     ["Use |cff66bbbba||b|r and |cff66bbbb||cffff0000red||r|r here, a || b || c"], ["||||"]),
    ("> ```\n> a | b\n> ```\n\n> [!TIP]\n> a | `b|c`", ["a || b", "a || |cff66bbbbb||c|r"], ["||||"]),
    ("> - one | two\n> - |cffff0000red|r", ["one || two", "|cffff0000red|r"], ["||||", "||cff"]),
    # nothing in a quote is read before its blocks are: a backslash in code stays, as outside one
    ("> `a\\*b` \\*c\\* |4x\\*y;", ["|cff66bbbba\\*b|r *c* |4x\\*y;"], []),
    # a UI escape sequence in a table cell doesn't end the cell; a |r or |n that isn't one does
    ("| |cffff0000red|r | x |\n|---|---|\n| |TInterface/X:0|t a | |Hitem:1|h[|cff00ff00i|r]|h |\n|r|n|\n| |cnIQ4:e|r | |Kq1|k |",
     ["|cff00dddd|cffff0000red|r|r  |cff808080|||r  |cff00ddddx|r", "|TInterface/X:0|t a  |cff808080|||r  |Hitem:1|h[|cff00ff00i|r]|h",
      "r  |cff808080|||r  n", "|cnIQ4:e|r  |cff808080|||r  |Kq1|k"], []),
    # an image in a quote: the text on each side of it is a quote, with its own color and bar
    ("> a ![](Interface/x) b", ["<p>|cffc0c0c0" + QBAR + "a|r</p><br /><img src=\"Interface/x\" /><p>|cffc0c0c0" + QBAR + "b|r</p>"], []),
    ("> ![](Interface/x)", ['<img src="Interface/x" />'], ["|cffc0c0c0", "|r"]),
    ("> a\n> > b <img src=\"y\"/> c", ["b|r|r</p><br /><img src=\"y\"/><p>|cffc0c0c0" + QBAR + "|cffa8a8a8" + QBAR + "c|r|r</p>"], []),
    # an uppercase tag is a tag: nothing in it is emphasis
    ('<A HREF="a" TITLE="*t*">x</A> y*', ['<A HREF="a" TITLE="*t*">x</A> y*'], []),
    # a tag that never ends is text, and so is what follows it
    ("<a \n\\*b\\* https://a.example <i>*c*</i>", ['&lt;a \n*b* <a href="https://a.example">https://a.example</a> <i>|cff00dd00c|r</i>'], []),
    # a link definition with no name defines nothing
    ("[]: x\n\ntext", ["<p>[]: x</p>", "<p>text</p>"], []),
    # the |h that starts a hash doesn't end a |H
    ("|H|`a` |Hfoo |`b`", ["<p>||H|||cff66bbbba|r ||Hfoo |||cff66bbbbb|r</p>"], []),
    # a url is as it was typed, with one | where there was one; the text shown has || for it
    ("[a](http://x/?a|b) ![](Interface/a|b) https://a.example/x|y z <https://a.example/?q=a|b>",
     ['<a href="http://x/?a|b">a</a>', '<img src="Interface/a|b"',
      '<a href="https://a.example/x|y">https://a.example/x||y</a> z',
      '<a href="https://a.example/?q=a|b">https://a.example/?q=a||b</a>'], []),
    ("[a][r]\n\n[r]: http://x/?a|b", ['<a href="http://x/?a|b">a</a>'], []),
    # < > that isn't a tag is text, with its | shown; a tag's attributes are left alone
    ('<y | z> *em* <a href="x|y">l</a>', ['&lt;y || z> |cff00dd00em|r <a href="x|y">l</a>'], []),
    # what a url counts as doesn't depend on how the same url was written earlier
    ("https://a.example\n\n**Q:**<https://a.example>", ["|cff00ddddQ:|r<a"], []),
    ("<https://a.example>\n\n**(x)**https://a.example b", ["**(x)**<a"], []),
    ("|A:_atlas_:0:0|a |TInterface/X/_a_/*b*:0|t |Hitem:1_*2*_3|h[_shown_]|h ||T*x*",
     ["|A:_atlas_:0:0|a |TInterface/X/_a_/*b*:0|t |Hitem:1_*2*_3|h[|cff00dd00shown|r]|h ||T|cff00dd00x|r"], []),
]


# Spec examples the library renders differently, for reasons other than emphasis:
# example number -> (why, the paragraphs it renders instead)
SPEC_EMPHASIS_DIFFERENCES = {
    475: ("SimpleHTML's <img> is a block, so it follows the paragraph", '<p>*</p><img src="foo" title="*"/>'),
    476: ("a tag left open is closed, since SimpleHTML can't parse it otherwise", '<p>**<a href="**"></a></p>'),
    477: ("a tag left open is closed, since SimpleHTML can't parse it otherwise", '<p>__<a href="__"></a></p>'),
}

EM, STRONG, STRONG_EM, CODE = "|cff00dd00", "|cff00dddd", "|cff80ffd0", "|cff66bbbb"


def spec_colors(html):
    """A spec example's html as the default config shows it: <em>, <strong> and <code> as colors,
    and an em right around a strong (or the reverse) as strong_em."""
    root = {"kind": None, "kids": []}
    stack = [root]
    for token in re.split(r"(</?(?:em|strong)>)", html.replace("&quot;", '"')):
        tag = re.fullmatch(r"<(/?)(em|strong)>", token)
        if not tag:
            if token:
                stack[-1]["kids"].append(token.replace("<code>", CODE).replace("</code>", "|r"))
        elif tag.group(1):
            stack.pop()
        else:
            stack[-1]["kids"].append({"kind": tag.group(2), "kids": []})
            stack.append(stack[-1]["kids"][-1])

    def show(node):
        if isinstance(node, str):
            return node
        kids, color = node["kids"], {None: None, "em": EM, "strong": STRONG}[node["kind"]]
        if color and len(kids) == 1 and not isinstance(kids[0], str) and kids[0]["kind"] != node["kind"]:
            kids, color = kids[0]["kids"], STRONG_EM
        inner = "".join(show(kid) for kid in kids)
        return color + inner + "|r" if color else inner

    return show(root)


def check_spec_emphasis(lua, failures):
    """The spec's emphasis examples render as the spec says, apart from the listed differences."""
    lib = lua.eval('(LibStub("LibSimpleHTMLMarkdown-1.0"))')
    render = lua.eval("function(r, s, o) return r:ToHTML(s, o) end")
    numbers = {number for number, _, _ in SPEC_EMPHASIS}
    for number in sorted(set(SPEC_EMPHASIS_DIFFERENCES) - numbers):
        failures.append("spec example %d: listed as a difference, but not an example" % number)
    for number, md, html in SPEC_EMPHASIS:
        want = SPEC_EMPHASIS_DIFFERENCES[number][1] if number in SPEC_EMPHASIS_DIFFERENCES else spec_colors(html)
        got = render(lib, md, None)
        # the line breaks between blocks aren't part of the comparison
        body = re.sub(r"\n*(</?p>)\n*", r"\1", got[len("<html><body>"):-len("</body></html>")]).strip()
        if body != re.sub(r"\n*(</?p>)\n*", r"\1", want):
            failures.append("spec example %d %r:\n    got  %s\n    want %s" % (number, md, body, want))
        for p in problems(got, md):
            failures.append("spec example %d %r: %s" % (number, md, p))


def check_unicode(lua, failures):
    """The Unicode tables are the Zs category, and the P and S categories of the version they name."""
    import unicodedata
    lib = lua.eval('(LibStub("LibSimpleHTMLMarkdown-1.0"))')

    def ranges(categories):
        out = []
        for cp in range(0x80, 0x110000):
            if unicodedata.category(chr(cp)).startswith(categories):
                if out and out[-1] == cp - 1:
                    out[-1] = cp
                else:
                    out += [cp, cp]
        return out

    for name, table, categories in (("unicode_spaces", lib.unicode_spaces, ("Zs",)),
                                    ("unicode_punctuation", lib.unicode_punctuation, ("P", "S"))):
        got = lua_list(table)
        if len(got) % 2 or any(a > b for a, b in zip(got[::2], got[1::2])) or any(
                b >= a for b, a in zip(got[1::2], got[2::2])):
            failures.append("unicode: %s isn't first and last code points in ascending order" % name)
        elif unicodedata.unidata_version == lib.unicode_version:
            if got != ranges(categories):
                failures.append("unicode: %s differs from Unicode %s" % (name, lib.unicode_version))
        else:
            # Another version of Python's data: a later one adds characters and seldom changes one's
            # category, so every character of the table must still be in these categories, and
            # the table must have nearly all of them.
            ours = {cp for a, b in zip(got[::2], got[1::2]) for cp in range(a, b + 1)}
            theirs = {cp for a, b in zip(*[iter(ranges(categories))] * 2) for cp in range(a, b + 1)}
            if len(ours - theirs) > 20 or len(theirs - ours) > len(theirs) // 10:
                failures.append("unicode: %s has %d characters Unicode %s doesn't, and lacks %d of its %d" % (
                    name, len(ours - theirs), unicodedata.unidata_version, len(theirs - ours), len(theirs)))


def check_speed(lua, failures):
    """Rendering time grows with the text, not with its square, for runs that never match."""
    import time
    lib = lua.eval('(LibStub("LibSimpleHTMLMarkdown-1.0"))')
    render = lua.eval("function(r, s, o) return r:ToHTML(s, o) end")
    shapes = {
        "openers": lambda n: "*a **b " * n,
        "closers": lambda n: "a* b** " * n,
        "inside words": lambda n: "a*b_" * n,
        "_ then _ and *": lambda n: "_a " * n + "_a* b_ " * n,
        "* then * and _": lambda n: "*a " * n + "*a_ b* " * n,
        "raw tags": lambda n: "a <b>x y</b> " * n,
        "closers in raw tags": lambda n: "*a <b>x* y</b> " * n,
        # blocks and tags: slow if each one is searched for from the start of the text, or the
        # text is put together again after each
        "tags with no end": lambda n: "<a " * n,
        "comments with no end": lambda n: "<!-- a " * n,
        "bare urls": lambda n: "https://a.example/x " * n,
        "html blocks": lambda n: "<div>\nx\n</div>\n\n" * n,
        "fenced code": lambda n: "```\ncode\n```\n\n" * n,
        "quotes": lambda n: "> q\n\n" * n,
        "lists": lambda n: "- a\n- b\n\ntext\n\n" * n,
        "code spans": lambda n: "`a` " * n,
        "aligned table": lambda n: "|a|b|\n|-|-|\n" + "|`x%d`|*y*|\n" * (n // 4),
        # each of these is slow if the search for a sequence's end starts over at every |
        "textures with no end": lambda n: "|T a " * n,
        "links with no end": lambda n: "|Ha |`b` " * n,
        "color codes around emphasis": lambda n: "|r" * n + "*a* " + "|cffff0000" * n + ("*|r" * n),
    }

    grid = lua.eval(GRID)

    def seconds(md):
        best = None
        for attempt in range(3):
            start = time.perf_counter()
            render(lib, md + " %d" % attempt, grid)  # a new text each time, so it isn't from the cache
            best = min(best or 1e9, time.perf_counter() - start)
        return best

    for name, shape in shapes.items():
        small, large = seconds(shape(2000)), seconds(shape(8000))
        # 4 times the text: about 4 times as long if linear, 16 if quadratic
        if large > 0.5 and large > 10 * small:
            failures.append("speed: %s: %.2fs for 4 times the text that took %.2fs" % (name, large, small))


# hard_breaks: (markdown, strings the output must contain, strings it must not contain)
HARD_BREAK_ASSERTIONS = [
    # every line break is one, and the markers that make one in Markdown aren't shown
    ("one\ntwo", ["<p>one<br/>two</p>"], []),
    ("one  \ntwo\\\nthree", ["one<br/>two<br/>three"], ["\\", " <br"]),
    # a blank line after a paragraph is an empty line, but not at the end of the document
    ("one\n\ntwo\n\n", ["<p>one</p><br />", "<p>two</p>"], ["two</p><br />"]),
    ("one\n# Head", ["<p>one</p>"], ["one</p><br />"]),
    # quotes and lists keep their own spacing; their lines break, each line starting with its bar
    ("> a\n> b\n>\n> c", [QBAR + "a<br />" + QBAR + "b<br />" + QBAR + NBSP + "<br />" + QBAR + "c"], []),
    ("- a\n  b\n- c", ["a<br/>b"], []),
    # code is untouched
    ("```\nx\ny\n```", [], ["x<br/>"]),
]


def check_hard_breaks(lua, failures):
    lib = lua.eval('(LibStub("LibSimpleHTMLMarkdown-1.0"))')
    render = lua.eval("function(r, s, o) return r:ToHTML(s, o) end")
    options = lua.eval("{ hard_breaks = true }")
    for md, present, absent in HARD_BREAK_ASSERTIONS:
        html = render(lib, md, options)
        for s in present:
            if s not in html:
                failures.append("hard_breaks %r: output lacks %r\n    %s" % (md, s, html))
        for s in absent:
            if s in html:
                failures.append("hard_breaks %r: output contains %r\n    %s" % (md, s, html))
        for p in problems(html, md):
            failures.append("hard_breaks %r: %s" % (md, p))
    # the option is part of the render cache's key
    if "<br" in render(lib, "one\ntwo", None):
        failures.append("hard_breaks: a render without the option came from the cache")


def check_cache(lua, failures):
    """Repeat renders come from the cache, and any change to the settings renders again."""
    lua.execute("""
        local l = LibStub("LibSimpleHTMLMarkdown-1.0")
        CACHE_RESULTS = {}
        local function note(name, ok) CACHE_RESULTS[#CACHE_RESULTS + 1] = ok and "" or name end
        local doc = "*em* and :check:"
        l.render_cache, l.render_cache_count = {}, 0
        local markdown, calls = l.markdown, 0
        l.markdown = function(...) calls = calls + 1 return markdown(...) end

        local first = l:ToHTML(doc)
        note("a repeat render wasn't served from the cache", l:ToHTML(doc) == first and calls == 1)

        l.config.em = "|cff123456"
        note("a change to the shared config served a stale render", l:ToHTML(doc):find("|cff123456em", 1, true))
        l.config.em = "|cff00dd00"
        note("the original config didn't come back from the cache", l:ToHTML(doc) == first)

        note("per-call options served a stale render", l:ToHTML(doc, { em = "|cffabcdef" }):find("|cffabcdefem", 1, true))
        local md = l:New({ [":check:"] = "CHECK" })
        note("a :New() renderer served the library's render", md:ToHTML(doc):find("CHECK", 1, true))
        md.config[":check:"] = "CHANGED"
        note("a change to a :New() renderer's settings served a stale render", md:ToHTML(doc):find("CHANGED", 1, true))

        local before = calls
        for i = 1, l.render_cache_limit + 5 do l:ToHTML("doc " .. i) end
        note("the cache grew past its limit", l.render_cache_count <= l.render_cache_limit)
        note("rendering stopped calling markdown", calls > before)
        l.markdown = markdown
    """)
    for problem in lua_list(lua.globals().CACHE_RESULTS):
        if problem:
            failures.append("cache: " + problem)


FUZZ_INLINE = [
    "word", "words here", "*em*", "**strong**", "***both***", "_em_", "__strong__", "snake_case", "~~gone~~",
    "==hi==", "x^2^", "H~2~O", "`code`", "``a ` b``", "`|cffff0000x`", "[link](https://a.example/b_(c))",
    "[ref]", "[ref][]", "[text][ref]", "![](Interface\\\\ICONS\\\\X 16x16)", "![](atlas:x 8x8)", "![](spell:133)",
    "![i](Interface\\\\X 12x12 inline)", "<https://q.example>", "https://bare.example/x.", "www.w.example",
    ":check:", ":nope:", "10:30", "{rt1}", "{Skull}", "&amp;", "&copy;", "&#169;", "&#x2014;", "&bogus;", "&",
    "AT&T", "|cff00ff00green|r", "|TInterface\\\\X:0|t", "<b>bold</b>", "</a>", '<a href="x">', "<br>", "x<y",
    "<3", ">", "\\*", "\\_", "\\#", "\\~", "\\^", "[^1]", "[^nope]", "{#id}", "é", "[", "]", "(", ")", "*", "_",
    "**", "~", "^", "=", "|", "||", "\\", "<!-- c -->", "<span>s</span>", "#tag", "a*b*c", "[x](spell:133)",
]


def fuzz_document(rng):
    """A random document built from every block and inline syntax, valid and malformed."""
    def inline():
        return " ".join(rng.choice(FUZZ_INLINE) for _ in range(rng.randint(1, 6)))

    def block(depth=0):
        kind = rng.randint(0, 17)
        if kind == 0:
            return "#" * rng.randint(1, 7) + rng.choice([" ", ""]) + inline() + rng.choice(["", " {#h}", " ##"])
        if kind == 1:
            return "\n".join(inline() + rng.choice(["", "  ", "\\"]) for _ in range(rng.randint(1, 3)))
        if kind in (2, 3):
            lines = []
            for _ in range(rng.randint(1, 5)):
                marker = rng.choice(["-", "*", "+", "1.", "2)", "a)", "b.", "i.", "ii]", "- [ ]", "- [x]"])
                lines.append(" " * rng.choice([0, 0, 2, 4, 1]) + marker + " " + inline())
                if rng.random() < 0.3:
                    lines.append(rng.choice(["", "  " + inline(), "      code", "  ***", "  > q"]))
            return "\n".join(lines) + rng.choice(["", "\n^"])
        if kind == 4:
            inner = block(depth + 1) if depth < 2 and rng.random() < 0.5 else inline()
            prefix = rng.choice(["> ", ">", "> > ", ">> "])
            head = rng.choice(["", "> [!NOTE]\n", "> [!WARNING]\n", "> [!bogus]\n"])
            return head + "\n".join(prefix + line for line in inner.split("\n")) + rng.choice(["", "\nlazy", "\n>"])
        if kind == 5:
            fence = rng.choice(["```", "~~~", "````", "```lua"])
            body = "\n".join(rng.choice(FUZZ_INLINE + ["```", "~~~", "<p>x</p>", "  x"]) for _ in range(rng.randint(0, 4)))
            return fence + "\n" + body + rng.choice(["\n" + fence.rstrip("lua"), "\n```", ""])
        if kind == 6:
            return "\n".join("    " + rng.choice(FUZZ_INLINE) for _ in range(rng.randint(1, 3)))
        if kind == 7:
            cols = rng.randint(1, 4)
            row = lambda: "| " + " | ".join(rng.choice(FUZZ_INLINE + ["", "a \\| b"]) for _ in range(rng.randint(1, cols + 1))) + " |"
            delim = "|" + "|".join(rng.choice(["---", ":-:", "--:", ":--", "x"]) for _ in range(cols)) + "|"
            return "\n".join([row(), delim] + [row() for _ in range(rng.randint(0, 3))])
        if kind == 8:
            return rng.choice(["<p>raw</p>", '<p align="center">c</p>', "<div>\n*d*\n</div>", "<hr/>", "<p>open",
                               "</p>", "<p><p>n</p></p>", "<h1>h</h1>", "<img src='x'/>", "<!-- c -->"])
        if kind == 9:
            return inline() + "\n: " + inline() + rng.choice(["", "\n: " + inline()])
        if kind == 10:
            return "[^1]: " + inline() + rng.choice(["", "\n  more"])
        if kind == 11:
            return "[ref]: " + rng.choice(["https://r.example", "atlas:x", "Interface\\\\X", "<https://r.example>"])
        if kind == 12:
            return rng.choice(["---", "***", "___", "* * *", "===", "^"])
        if kind == 13:
            return inline() + "\n" + rng.choice(["===", "---"])
        if kind == 14:
            return ": " + inline()
        if kind == 15:
            return "\t" + inline() + "\n \t" + inline()
        if kind == 16:
            return "\n".join(block(depth + 1) for _ in range(2)) if depth < 2 else inline()
        return inline()

    return rng.choice(["\n", "\n\n", "\r\n"]).join(block() for _ in range(rng.randint(1, 8)))


def check_fuzz(lua, failures):
    """Random documents must render, and render to markup SimpleHTML can parse."""
    import random
    seed = int(os.environ.get("FUZZ_SEED", "1"))
    count = int(os.environ.get("FUZZ_COUNT", "400"))
    lib = lua.eval('(LibStub("LibSimpleHTMLMarkdown-1.0"))')
    render = lua.eval(
        "function(lib, s, o) local ok, r = pcall(lib.ToHTML, lib, s, o) if ok then return r end return 'ERROR: ' .. tostring(r) end")
    hard = lua.eval("{ hard_breaks = true }")
    grid = lua.eval('{ table_font = "GameFontHighlight", table_width = 400, table_link_format = "[|H%s|h%s|h]" }')
    rng, reported = random.Random(seed), 0
    for i in range(count):
        md = fuzz_document(rng)
        # each document with the default settings, with hard_breaks, and with aligned tables if it has any
        bad = problems(render(lib, md, None), md) + ["hard_breaks: " + p for p in problems(render(lib, md, hard), md)]
        if "|" in md:
            bad += ["table_font: " + p for p in problems(render(lib, md, grid), md)]
        if bad and reported < 5:
            reported += 1
            failures.append("fuzz (FUZZ_SEED=%d, document %d): %s\n    markdown: %r" % (seed, i, "; ".join(bad), md))
        elif bad:
            reported += 1
    if reported > 5:
        failures.append("fuzz: %d more documents failed" % (reported - 5))


RULE = "|TInterface\\Buttons\\WHITE8X8:1:"
GRID = '{ table_font = "GameFontHighlight" }'


def check_tables(lua, failures):
    """Tables with a font have aligned columns; ones that can't be laid out keep the separators."""
    lib = lua.eval('(LibStub("LibSimpleHTMLMarkdown-1.0"))')
    render = lua.eval("function(r, s, o) return r:ToHTML(s, o) end")
    measure = lua.eval('function(s) return LibStub("LibSimpleHTMLMarkdown-1.0").measure_text(s, "f", 12, "", 1) end')

    def fail(what, html):
        failures.append("tables: %s\n    %s" % (what, html))

    def lines(html):
        """The table's lines, without the tags around it."""
        body = re.search(r"<p>((?:(?!</p>).)*%s.*?)</p>" % re.escape(RULE), html, re.S)
        return [line for line in body.group(1).split("<br />") if line.strip()] if body else []

    def width(text):
        return measure(re.sub(r"<[^>]*>", "", text))

    # (markdown, lines before the rule, each line's (text, left edge or right edge or center))
    md = ("| Name | Cost | Mid |\n|:-----|-----:|:---:|\n| A | 2% | x |\n| Long *name* | 1000 | wide one |\n"
          "| ![](spell:133) i | `a\\|b` | [l](u) |\n| | 7 | |")
    html = render(lib, md, lua.eval(GRID))
    rows = lines(html)
    if len(rows) != 6 or not rows[1].startswith(RULE):
        fail("want a header, a rule, and 4 rows", html)
    else:
        total = width(rows[0])
        if any(abs(width(row) - total) > 0.51 for row in rows):
            fail("rows differ in width: %s" % [width(row) for row in rows], html)
        # columns: 9 characters (54), 4 (24), and 8 (48), with gaps of 16
        for row, text, start in ((0, "Name", 0), (0, "Cost", 70), (0, "Mid", 110 + 15), (2, "A", 0), (2, "2%", 82),
                                 (2, "x", 110 + 21), (3, "1000", 70), (3, "wide one", 110), (4, "a||b", 76),
                                 (4, "<a", 110 + 21), (5, "7", 88)):
            at = width(rows[row][:rows[row].index(text)])
            if abs(at - start) > 0.51:
                fail("%r starts at %s, not %s" % (text, at, start), html)
        if total != 158:
            fail("the table is %s wide, not 158" % total, html)
        if "\n" in "".join(rows) or "|||r" in html:
            fail("a newline or separator in the grid", html)

    # the table keeps its separators when it's too wide, has a line break or image, or starts an item
    small = "| a | b |\n|---|---|\n| c | d |"  # 6 + 16 + 6 = 28 wide
    for what, text, options, grid in (
            ("fits exactly", small, "table_width = 28", True),
            ("too wide", small, "table_width = 27.9", False),
            ("too wide in a quote", "> " + small.replace("\n", "\n> "), "table_width = 28", False),
            ("in a quote", "> " + small.replace("\n", "\n> "), "table_width = 40", True),
            ("in an alert", "> [!NOTE]\n> " + small.replace("\n", "\n> "), "table_width = 40", True),
            ("in a list item", "- x\n\n    " + small.replace("\n", "\n    "), "table_width = 46", True),
            ("too wide in a list item", "- x\n\n    " + small.replace("\n", "\n    "), "table_width = 45", False),
            ("starting a list item", "- " + small.replace("\n", "\n  ") + "\n\n  x", "", False),
            ("in a quote in a list", "- x\n\n  > " + small.replace("\n", "\n  > "), "", False),
            ("a line break", small.replace("d", "d<br>e"), "", False),
            ("a || before an n", small.replace("d", "d\\|ne"), "", True),
            ("an image", small.replace("d", "![](x.png)"), "", False),
            ("no such font", small, 'table_font = "NoSuchFont"', False),
            ("a font as a list", small, 'table_font = { "f", 12, "" }', True)):
        html = render(lib, text, lua.eval('{ table_font = "GameFontHighlight", %s }' % options)
                      if "table_font" not in options else lua.eval("{ %s }" % options))
        if (RULE in html) != grid or ("|||r" in html) == grid:
            fail("%s: %s aligned columns" % (what, "no" if grid else "unexpected"), html)
        for p in problems(html, text):
            fail("%s: %s" % (what, p), html)

    # in a list or quote, every row starts at the same place
    for text, lead in (("- x\n\n    " + small.replace("\n", "\n    "), 18), ("> " + small.replace("\n", "\n> "), 7.8),
                       ("> - x\n>\n>     " + small.replace("\n", "\n>     "), 25.8),
                       ("- x\n  - y\n\n      " + small.replace("\n", "\n      "), 36)):
        html = render(lib, text, lua.eval(GRID))
        rows = lines(html)
        rule = next((i for i, row in enumerate(rows) if RULE in row), None)
        if rule is None:
            fail("%r: no aligned columns" % text, html)
            continue
        # SimpleHTML shows a newline as a space, so one before a row would move it, and counts here
        starts = [width(row[:row.index(first)]) for row, first in
                  zip(rows[rule - 1:rule + 2], ("|cff00dddda|r", RULE, "c|T"))]
        if any(abs(start - lead) > 0.01 for start in starts):
            fail("%r: rows start at %s, not %s" % (text, starts, lead), html)

    # a frame's link format is part of a link's width, and no rule can be asked for
    link = "| [l](u) |\n|---|"
    html = render(lib, link, lua.eval('{ table_font = "GameFontHighlight", table_link_format = "[|H%s|h%s|h]" }'))
    if RULE + "18:" not in html:
        fail("the link format isn't measured", html)
    if RULE in render(lib, small, lua.eval('{ table_font = "GameFontHighlight", table_rule = false }')):
        fail("table_rule = false still has a rule", html)

    # settings read from a frame, which the caller's settings and the renderer's own override
    lua.execute(r"""
        local l = LibStub("LibSimpleHTMLMarkdown-1.0")
        SHOWN = {}
        local frame = { GetFont = function(_, tag) return tag == "p" and "f" or nil, 12, "" end,
            GetWidth = function() return 28 end, GetEffectiveScale = function() return 0.5 end,
            GetHyperlinkFormat = function() return "|H%s|h%s|h" end, SetText = function(_, s) SHOWN[#SHOWN + 1] = s end }
        local doc = "| a | b |\n|---|---|\n| c | d |"
        SHOWN.html = l:SetText(frame, doc)
        l:SetText(frame, doc, { table_width = 10 })
        l:New({ table_width = 10 }):SetText(frame, doc)
        frame.GetWidth = function() return 0 end
        l:SetText(frame, doc)

        -- a font object that changes, or a new scale, renders again; the same font doesn't
        local font, before = { size = 12 }, nil
        font.GetFont = function(self) return "f", self.size, "" end
        TABLE_CACHE = {}
        local function renders() before = MEASURED l:ToHTML(doc .. " ", { table_font = font }) return MEASURED > before end
        TABLE_CACHE[1], TABLE_CACHE[2] = renders(), not renders()
        font.size = 14
        TABLE_CACHE[3] = renders()
        UIParent = { GetEffectiveScale = function() return 0.7 end }
        TABLE_CACHE[4] = renders()
        UIParent = nil
        -- text that couldn't be measured is measured again next time
        local measure = l.measure_text
        l.measure_text = function() return 0 end
        font.size = 15
        TABLE_CACHE[5] = l:ToHTML(doc, { table_font = font }):find("WHITE8X8", 1, true) == nil
        l.measure_text = measure
        TABLE_CACHE[6] = l:ToHTML(doc, { table_font = font }):find("WHITE8X8", 1, true) ~= nil
    """)
    shown = lua.globals().SHOWN
    if [RULE in shown[i] for i in range(1, 5)] != [True, False, False, True] or shown.html != shown[1]:
        fail("SetText didn't fit the table to the frame", [shown[i] for i in range(1, 5)])
    if lua_list(lua.globals().TABLE_CACHE) != [True] * 6:
        fail("the cache doesn't follow the font", lua_list(lua.globals().TABLE_CACHE))


def check_measure_text(failures):
    """measure_text sets its FontString up for the font and scale, and reuses it."""
    lua = lua51.LuaRuntime(unpack_returned_tuples=True)
    lua.execute("strmatch = string.match; strfind = string.find")
    lua.execute(read(ROOT, "LibStub", "LibStub.lua"))
    lua.execute(read(ROOT, "LibSimpleHTMLMarkdown.lua"))
    got = lua.execute(r"""
        local l, log = LibStub("LibSimpleHTMLMarkdown-1.0"), {}
        local function note(name) return function(_, ...) log[#log + 1] = name .. table.concat({ ... }, ",") end end
        CreateFrame = function()
            log[#log + 1] = "create"
            return { Hide = note("hide"), SetScale = note("scale"), CreateFontString = function()
                return { SetFont = note("font"), SetText = note("text"), GetUnboundedStringWidth = function() return 7 end }
            end }
        end
        l.measure_text("a", "f", 12, "", 0.5)
        l.measure_text("b", "f", 12, "", 0.5)
        local width = l.measure_text("c", "f", 12, "", 1)
        return table.concat(log, " ") .. "=" .. width
    """)
    want = "create hide scale0.5 fontf,12, texta textb scale1 fontf,12, textc=7"
    if got != want:
        failures.append("measure_text: got %r, want %r" % (got, want))


def check_fallback(lua, failures):
    """A render error is reported to the error handler, and the text is shown as plain paragraphs."""
    lua.execute("""
        local l = LibStub("LibSimpleHTMLMarkdown-1.0")
        local markdown = l.markdown
        REPORTED = nil
        geterrorhandler = function() return function(message) REPORTED = message end end
        l.raise_errors, l.render_cache, l.render_cache_count = false, {}, 0
        l.markdown = function() error("boom") end
        FALLBACK = l:ToHTML("A <b>bold</b> & |cffff0000red|r line\\nnext line\\n\\nsecond paragraph")
        l.markdown, l.raise_errors, geterrorhandler = markdown, true, nil
    """)
    html, reported = lua.globals().FALLBACK, lua.globals().REPORTED
    want = ("<html><body><p>A &lt;b&gt;bold&lt;/b&gt; &amp; ||cffff0000red||r line<br />next line</p>\n"
            "<p>second paragraph</p></body></html>")
    if html != want:
        failures.append("fallback: got %r, want %r" % (html, want))
    if not reported or "boom" not in reported:
        failures.append("fallback: the error wasn't reported to the error handler: %r" % reported)
    for p in problems(html, ""):
        failures.append("fallback: " + p)


def check_game_icons(lua, failures):
    """game_icon uses the client's API: C_Spell and C_Item on Retail, the older globals on Classic."""
    lua.execute("""
        local l = LibStub("LibSimpleHTMLMarkdown-1.0")
        ICONS = {}
        C_Spell = { GetSpellTexture = function(id) return id == 133 and 135812 or nil end }
        C_Item = { GetItemIconByID = function(id) return 134414 end }
        C_CurrencyInfo = { GetCurrencyInfo = function(id) return { iconFileID = 1455894 } end }
        GetAchievementInfo = function(id) return id, "n", 10, true, 1, 1, 1, "d", 0, 236496 end
        ICONS[1] = l.game_icon("spell", "133")
        ICONS[2] = l.game_icon("spell", "999")
        ICONS[3] = l.game_icon("item", "6948")
        ICONS[4] = l.game_icon("currency", "1792")
        ICONS[5] = l.game_icon("achievement", "6")
        C_Spell, C_Item = nil, nil
        GetSpellTexture = function(id) return "Interface\\\\ICONS\\\\Spell_Fire_FlameBolt" end
        GetItemIcon = function(id) error("no such item") end
        ICONS[6] = l.game_icon("spell", "133")
        ICONS[7] = l.game_icon("item", "1")
        C_CurrencyInfo, GetAchievementInfo, GetSpellTexture, GetItemIcon = nil, nil, nil, nil
    """)
    got = [str(x) for x in lua_list(lua.globals().ICONS)]
    q = "Interface\\ICONS\\INV_Misc_QuestionMark"
    want = ["135812", q, "134414", "1455894", "236496", "Interface\\ICONS\\Spell_Fire_FlameBolt", q]
    if got != want:
        failures.append("game_icon: got %r, want %r" % (got, want))


def check_headings(lua, failures):
    lib = lua.eval('(LibStub("LibSimpleHTMLMarkdown-1.0"))')
    headings = lua.eval('function(l, s) local o = {} for _, h in ipairs(l:GetHeadings(s)) do '
                        'o[#o + 1] = h.level .. ":" .. h.id .. "=" .. h.text end return table.concat(o, " | ") end')
    got = headings(lib, "# Intro\n## Setup {#custom}\n## Intro\n#### Deep **one**\nSetext\n---\n"
                        "```\n# not a heading\n```\n- # in a list")
    want = "1:intro=Intro | 2:custom=Setup | 2:intro-1=Intro | 4:deep-one=Deep **one** | 2:setext=Setext"
    if got != want:
        failures.append("GetHeadings: got %r, want %r" % (got, want))


def check_upgrade(failures):
    """A newer copy of the library keeps the config changes AddOns made to the older one."""
    source = read(ROOT, "LibSimpleHTMLMarkdown.lua")

    def load(lua, minor):
        lua.execute(re.sub(r"local\s+MARKDOWN10_MINOR = \d+", "local MARKDOWN10_MINOR = %d" % minor, source, count=1))
        return lua.eval('(LibStub("LibSimpleHTMLMarkdown-1.0"))')

    lua = lua51.LuaRuntime(unpack_returned_tuples=True)
    lua.execute("strmatch = string.match; strfind = string.find")
    lua.execute(read(ROOT, "LibStub", "LibStub.lua"))

    # from minor 2 and earlier, which kept no copy of their defaults
    lib = load(lua, 1000)
    lib.config_defaults = None
    lib.config.strong = "|cffffcc00"
    lib.config.custom = "kept"
    lib = load(lua, 1001)
    if lib.config.strong != "|cffffcc00" or lib.config.custom != "kept" or lib.config.em != "|cff00dd00":
        failures.append("upgrade: changes made under a copy without config_defaults weren't kept")

    # from a copy with defaults: changed keys are kept, the rest take the new copy's defaults
    lib.config.em = "|cffff9966"
    # code left at an older default that the new copy changed
    lua.execute('local l = LibStub("LibSimpleHTMLMarkdown-1.0") l.config_defaults.code = "|cff000000" l.config.code = "|cff000000"')
    lib = load(lua, 1002)
    if lib.config.em != "|cffff9966" or lib.config.strong != "|cffffcc00":
        failures.append("upgrade: changes made under a copy with config_defaults weren't kept")
    if lib.config.code != "|cff66bbbb":
        failures.append("upgrade: a key left at its old default didn't take the new default")


def check_state(lua, failures):
    lib = lua.eval('(LibStub("LibSimpleHTMLMarkdown-1.0"))')
    render = lua.eval("function(r, s, o) return r:ToHTML(s, o) end")

    # an unclosed fence in one document doesn't turn the next into code
    render(lib, "```\nnever closed")
    if "|cff66bbbb" in render(lib, "plain"):
        failures.append("state: an unclosed fence leaked into the next document")

    # h4 follows the renderer's strong color, and can be shown as h3 as before
    if "<p>|cffffcc00Four|r</p>" not in render(lib, "#### Four", lua.eval('{ strong = "|cffffcc00" }')):
        failures.append("state: h4 didn't take the strong color from the settings")
    as_h3 = lua.eval('{ h4 = "<h3>", ["/h4"] = "</h3><br />", h4_style = false }')
    if "<h3>Four</h3>" not in render(lib, "#### Four", as_h3):
        failures.append("state: h4 couldn't be set back to <h3>")

    # per-call options don't stick, and don't change the shared config
    options = lua.eval('{ em = "|cffff0000" }')
    if "|cffff0000a" not in render(lib, "*a*", options):
        failures.append("state: per-call options weren't applied")
    if "|cffff0000" in render(lib, "*a*") or lib.config.em != "|cff00dd00":
        failures.append("state: per-call options changed the shared config")

    # emphasis strings that are other markers' characters aren't read as those markers
    markers = lua.eval('{ em = "~", ["/em"] = "~", strong = "^", ["/strong"] = "^" }')
    in_link = render(lib, "[*a* **b**](u) *c*", markers)
    if '<a href="u">~a~ ^b^</a> ~c~' not in in_link:
        failures.append("config: em and strong strings in a link's text were read as markup: %r" % in_link)
    shortcode = lua.eval('{ em = ":check:", ["/em"] = "" }')
    in_link = render(lib, "[*a*](u)", shortcode)
    if '<a href="u">:check:a</a>' not in in_link:
        failures.append("config: an em string in a link's text was read as a shortcode: %r" % in_link)
    if "<p>~a~ ^b^</p>" not in render(lib, "*a* **b**", markers):
        failures.append("state: em and strong strings were read as markup: " + render(lib, "*a* **b**", markers))

    # a :New() renderer has its own settings and falls back to the library's
    md = lua.eval('(LibStub("LibSimpleHTMLMarkdown-1.0"):New({ strong = "|cff0000ff" }))')
    out = render(md, "*a* **b**")
    if "|cff0000ffb" not in out or "|cff00dd00a" not in out:
        failures.append("state: a :New() renderer didn't combine its settings with the defaults: " + out)
    if "|cff0000ff" in render(lib, "**b**"):
        failures.append("state: a :New() renderer changed the shared config")
    lib.config.em = "|cff123456"
    if "|cff123456a" not in render(md, "*a*"):
        failures.append("state: a :New() renderer didn't pick up a change to the library's config")
    lib.config.em = "|cff00dd00"

    # a table that isn't all strings is rejected without erroring
    lua.execute("print = function() end")
    if render(lib, lua.eval("{ 'a', 1 }")) != "":
        failures.append("state: a table with a non-string item wasn't rejected")


def main():
    update = "--update" in sys.argv[1:]
    lua = load_lua()
    lib = lua.eval('(LibStub("LibSimpleHTMLMarkdown-1.0"))')
    render = lua.eval(
        "function(lib, s, o) local ok, r = pcall(lib.ToHTML, lib, s, o) if ok then return r end return 'ERROR: ' .. tostring(r) end")

    failures, written, expected_files = [], 0, set()
    docs = documents(lua)
    for group, name, md, options in docs:
        html = render(lib, md, options)
        for p in problems(html, md):
            failures.append("%s/%s: %s" % (group, name, p))

        path = os.path.join(GOLDEN, group, name + ".html")
        expected_files.add(os.path.normcase(path))
        old = read(path) if os.path.exists(path) else None
        if update and old != html:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(html)
            written += 1
        elif old is None:
            failures.append("%s/%s: no golden file (run with --update to create it)" % (group, name))
        elif old != html:
            failures.append("%s/%s: output differs from tests/golden/%s/%s.html" % (group, name, group, name))

    if os.path.isdir(GOLDEN):
        for dirpath, _, files in os.walk(GOLDEN):
            for file in files:
                path = os.path.join(dirpath, file)
                if os.path.normcase(path) not in expected_files:
                    if update:
                        os.remove(path)
                        written += 1
                    else:
                        failures.append("golden file with no document: " + os.path.relpath(path, TESTS))

    for md, present, absent in ASSERTIONS:
        html = render(lib, md, None)
        for s in present:
            if s not in html:
                failures.append("assertion %r: output lacks %r\n    %s" % (md, s, html))
        for s in absent:
            if s in html:
                failures.append("assertion %r: output contains %r\n    %s" % (md, s, html))

    check_spec_emphasis(lua, failures)
    check_unicode(lua, failures)
    check_speed(lua, failures)
    check_state(lua, failures)
    check_hard_breaks(lua, failures)
    check_upgrade(failures)
    check_headings(lua, failures)
    check_cache(lua, failures)
    check_tables(lua, failures)
    check_measure_text(failures)
    check_fallback(lua, failures)
    check_game_icons(lua, failures)
    check_fuzz(lua, failures)

    if update:
        print("updated %d golden files" % written)
    for f in failures:
        print("FAIL " + f)
    print("%d documents, %d assertions, %d spec examples (%d rendered differently, see SPEC_EMPHASIS_DIFFERENCES): %s" % (
        len(docs), len(ASSERTIONS), len(SPEC_EMPHASIS), len(SPEC_EMPHASIS_DIFFERENCES),
        "%d failures" % len(failures) if failures else "all passed"))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
