"""
Hook MkDocs: biến bài viết markdown thường thành giao diện kiểu diễn đàn hỏi đáp.

- Trang chủ: thay <!-- FEED --> bằng danh sách thẻ bài viết, đọc từ front matter của từng bài.
- Trang bài viết: bọc mỗi mục "## N. ..." trong <section class="post-sec sec-xxx"> để CSS tạo kiểu riêng,
  chuyển "Câu hỏi + blockquote" thành thread hỏi đáp, thêm cột "độ hot" bên cạnh tiêu đề.

Markdown gốc không cần thay đổi gì: mọi biến đổi chỉ diễn ra lúc build.
"""

import html
import re

from mkdocs.utils.meta import get_data

SKIP_PAGES = {"index.md", "tags.md"}

# (điều kiện nhận diện heading, key dùng cho class CSS)
SECTION_RULES = [
    (lambda t: "STAR" in t, "star"),
    (lambda t: t.startswith("1."), "context"),
    (lambda t: t.startswith("2."), "why"),
    (lambda t: t.startswith("3."), "fix"),
    (lambda t: t.startswith("4."), "code"),
    (lambda t: t.startswith("5."), "answer"),
    (lambda t: t.startswith("6."), "followup"),
    (lambda t: t.startswith("7."), "recap"),
]

H2_SPLIT = re.compile(r"(?=<h2[\s>])")
H2_TEXT = re.compile(r"<h2[^>]*>(.*?)</h2>", re.S)
TAGS = re.compile(r"<[^>]+>")
TRAILING_HR = re.compile(r"\s*<hr\s*/?>\s*$")
FOLLOWUP = re.compile(r"<p><strong>(.+?)</strong></p>\s*<blockquote>\s*(.+?)\s*</blockquote>", re.S)
ANSWER = re.compile(r"<p><strong>Câu hỏi:</strong>\s*(.+?)</p>\s*<blockquote>\s*(.+?)\s*</blockquote>", re.S)


# ---------- Menu: đổi tên thư mục thành tên phần ----------

def on_nav(nav, config, files, **kwargs):
    parts = config.extra.get("parts", {})
    for item in nav.items:
        if not item.is_section or not item.children:
            continue
        first = next((c for c in item.children if c.is_page), None)
        if first is None:
            continue
        folder = first.file.src_uri.split("/", 1)[0]
        item.title = parts.get(folder, item.title)
    return nav


# ---------- Trang chủ: feed ----------

def _inline_code(text: str) -> str:
    """Escape HTML rồi đổi `code` thành <code>code</code>."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(text))


def _collect_posts(files, parts):
    posts = []
    for f in files.documentation_pages():
        if f.src_uri in SKIP_PAGES:
            continue
        with open(f.abs_src_path, encoding="utf-8") as fh:
            _, meta = get_data(fh.read())
        if "number" in meta:
            folder = f.src_uri.split("/", 1)[0]
            meta["part"] = parts.get(folder, folder)   # tên phần lấy theo thư mục, giống menu
            posts.append((meta, f))
    return sorted(posts, key=lambda p: p[0]["number"])


def _part_short(part: str) -> str:
    return part.split(":", 1)[-1].strip()


def _render_feed(posts, planned: int) -> str:
    parts = list(dict.fromkeys(m["part"] for m, _ in posts))
    filters = ['<button class="chip is-active" data-filter="all">Tất cả</button>']
    filters += [
        f'<button class="chip" data-filter="{html.escape(p)}">{html.escape(_part_short(p))}</button>'
        for p in parts
    ]

    cards = []
    for meta, f in posts:   # đã sắp xếp theo số bài tăng dần
        tags = "".join(f'<span class="tag">{html.escape(t)}</span>' for t in meta.get("tags", []))
        cards.append(
            f'<a class="feed-card" href="{f.url}" data-part="{html.escape(meta["part"])}">'
            f'<div class="card-top">'
            f'<span class="card-no">Bài {meta["number"]:02d}</span>'
            f'<span class="part">{html.escape(_part_short(meta["part"]))}</span>'
            f"</div>"
            f'<div class="feed-title">{_inline_code(meta["title"])}</div>'
            f'<p class="feed-desc">{_inline_code(meta.get("description", ""))}</p>'
            f'<div class="feed-tags">{tags}</div>'
            f'<div class="card-foot">'
            f'<span class="hot" title="Mức độ hay gặp khi phỏng vấn (1–5)">▲ {meta.get("frequency", "-")} độ hot</span>'
            f'<span>{meta.get("read_time", "?")} phút đọc</span>'
            f'<span class="level">{html.escape(str(meta.get("level", "")))}</span>'
            f"</div></a>"
        )

    stats = (
        f'<div class="feed-stats"><span><b>{len(posts)}</b> bài đã viết</span>'
        f"<span><b>{planned}</b> bài dự kiến</span>"
        f"<span><b>{len(parts)}</b> chủ đề</span></div>"
    )
    return (
        f'<div class="feed">{stats}'
        f'<div class="feed-filters">{"".join(filters)}</div>'
        f'<div class="feed-grid">{"".join(cards)}</div></div>'
    )


def on_page_markdown(markdown, page, config, files, **kwargs):
    # Thêm số bài vào tiêu đề (menu, tab trình duyệt, nút Trước/Sau): "08. Có @Transactional..."
    if "number" in page.meta:
        page.title = f'{page.meta["number"]:02d}. {page.meta["title"]}'

    if "<!-- FEED -->" not in markdown:
        return markdown
    planned = config.extra.get("planned_posts", 0)
    posts = _collect_posts(files, config.extra.get("parts", {}))
    return markdown.replace("<!-- FEED -->", _render_feed(posts, planned))


# ---------- Trang bài viết ----------

def _section_key(h2_html: str) -> str:
    text = TAGS.sub("", h2_html).strip()
    for match, key in SECTION_RULES:
        if match(text):
            return key
    return "other"


def _strip_quotes(question: str, answer: str) -> tuple[str, str]:
    """Bỏ dấu ngoặc kép bao quanh câu hỏi và câu trả lời (trong markdown viết dạng lời nói)."""
    question = re.sub(r'^(<em>)?\s*["“]\s*', r"\1", question.strip())
    question = re.sub(r'\s*["”]\s*(</em>)?$', r"\1", question)
    answer = re.sub(r'^<p>\s*["“]\s*', "<p>", answer.strip())
    answer = re.sub(r'\s*["”]\s*</p>$', "</p>", answer)
    return question, answer


def _thread(question: str, answer: str, accepted: bool) -> str:
    question, answer = _strip_quotes(question, answer)
    cls = "thread accepted" if accepted else "thread"
    return (
        f'<div class="{cls}">'
        f'<div class="thread-q"><div class="who"><span class="avatar">👔</span>Interviewer</div>'
        f"<p>{question}</p></div>"
        f'<div class="thread-a"><div class="who"><span class="avatar">🧑‍💻</span>Bạn trả lời</div>'
        f"{answer}</div></div>"
    )


def on_page_content(html_, page, config, files, **kwargs):
    if "number" not in page.meta:
        return html_

    head, *sections = H2_SPLIT.split(html_)

    out = []
    for sec in sections:
        m = H2_TEXT.match(sec)
        key = _section_key(m.group(1)) if m else "other"
        sec = TRAILING_HR.sub("", sec)
        if key == "answer":
            sec = ANSWER.sub(lambda x: _thread(x.group(1), x.group(2), accepted=True), sec)
        elif key == "followup":
            sec = FOLLOWUP.sub(lambda x: _thread(x.group(1), x.group(2), accepted=False), sec)
        out.append(f'<section class="post-sec sec-{key}">{sec}</section>')

    meta = page.meta
    rail = (
        f'<div class="rail" title="Mức độ hay gặp khi phỏng vấn (1–5)">'
        f'<span class="freq">{meta.get("frequency", "-")}</span><span class="freq-label">độ hot</span>'
        f'<span class="level">{html.escape(str(meta.get("level", "")))}</span></div>'
    )
    header = f'<div class="post-head">{rail}<div class="post-head-main">{TRAILING_HR.sub("", head)}</div></div>'
    return header + "".join(out)
