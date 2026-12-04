# Qingdao Official Policy Sources

## Seed Sources

1. **青岛政务网 · 人社人才服务与青年就业创业专栏**：覆盖高校毕业生住房补贴、一次性创业补贴、小微企业就业补贴及青年人才举措。
2. **青岛市住房保障和租赁服务监管平台（`zhufang.qingdao.gov.cn`）**：覆盖租赁型人才住房与保障性租赁住房配租公告及政策法规。

## Implemented Seed Registry

| source_key | 入口 | 列表选择器 | 标题/日期选择器 | 分类 |
| :--- | :--- | :--- | :--- | :--- |
| `qingdao_zhufang_rczf` | `https://zhufang.qingdao.gov.cn/rczf` | `div.event-content h4` | `a` / 无 | `rental_housing` |
| `qingdao_hrss_jycy` | `https://hrss.qingdao.gov.cn/zq_47/jycy_47/tzgg_47/` | `div.zjk.zcfgm div.listChangeDiv a` | `a[title]` / `em` | `employment` |
| `qingdao_qd_jyzc` | `http://www.qingdao.gov.cn/zfwf/zdlyzl/jiuyefw/jyzc/` | `div.right_list_news ul li` | `a.name` / `span.dateTime` | `employment` |
| `qingdao_qd_jyzxgg` | `http://www.qingdao.gov.cn/zfwf/zdlyzl/jiuyefw/zxgg/` | `div.right_list_news ul li` | `a.name` / `span.dateTime` | `employment` |
| `qingdao_qd_zfzc` | `http://www.qingdao.gov.cn/zfwf/zdlyzl/zffw/zfzc/` | `div.right_list_news ul li` | `a.name` / `span.dateTime` | `housing_subsidy` |
| `qingdao_qd_zfzxgg` | `http://www.qingdao.gov.cn/zfwf/zdlyzl/zffw/zxgg/` | `div.right_list_news ul li` | `a.name` / `span.dateTime` | `rental_housing` |

目录页第 2–5 页使用 `index_1.shtml` … `index_4.shtml` 规律；以 `/` 结尾的 `base_url` 由采集器自动翻页，`/rczf` 单页源不追加页码。

## Multimodal Extraction Rules

- `cleaned_text_len >= 150`: classify as `TEXT`, send directly to DeepSeek.
- `cleaned_text_len < 150` and valid content images present (excluding QR codes, icons, logos): classify as `IMAGE`, persist `media_urls`, run VLM image-to-text, then send unified text to DeepSeek.
- `.pdf` / `.docx` attachment detected: classify as `ATTACHMENT`, extract text via `pdfplumber` / `python-docx`; if extracted PDF text `< 100` chars, fall back to VLM.
