# Qingdao Official Policy Sources

## Seed Sources

1. **青岛政务网 · 人社人才服务与青年就业创业专栏**：覆盖高校毕业生住房补贴、一次性创业补贴、小微企业就业补贴及青年人才举措。
2. **青岛市住房保障和租赁服务监管平台（`zhufang.qingdao.gov.cn`）**：覆盖租赁型人才住房与保障性租赁住房配租公告及政策法规。

## Multimodal Extraction Rules

- `cleaned_text_len >= 150`: classify as `TEXT`, send directly to DeepSeek.
- `cleaned_text_len < 150` and valid content images present (excluding QR codes, icons, logos): classify as `IMAGE`, persist `media_urls`, run VLM image-to-text, then send unified text to DeepSeek.
- `.pdf` / `.docx` attachment detected: classify as `ATTACHMENT`, extract text via `pdfplumber` / `python-docx`; if extracted PDF text `< 100` chars, fall back to VLM.
