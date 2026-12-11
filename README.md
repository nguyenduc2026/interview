# Ôn phỏng vấn Backend qua bài toán thực tế

Blog: **https://nguyenduc2026.github.io/interview/**

Mỗi bài bắt đầu từ một sự cố thật: vì sao xảy ra, sửa thế nào, trả lời phỏng vấn ra sao.
Java 21 · Spring Boot 3 · PostgreSQL.

- Danh sách bài: [java_spring_boot/overview.md](java_spring_boot/overview.md)
- Bài viết (markdown): [java_spring_boot/sources/docs/](java_spring_boot/sources/docs/)

## Chạy trên máy

```bash
cd java_spring_boot/sources
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt     # Linux/macOS: .venv/bin/pip
.venv/Scripts/mkdocs serve                         # mở http://127.0.0.1:8000
```

Đẩy lên nhánh `main` thì GitHub Actions tự build và deploy lên GitHub Pages.
