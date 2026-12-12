# Ti?n ?? n?p t?i li?u v?o RAG

## M?c ??ch

Hi?n th? stage v? ph?n tr?m ??c l??ng khi n?p PDF, DOCX, TXT, MD, PY, CSV.
Backend yield ti?n ?? tr?c ti?p; frontend gi? giao di?n hi?n c?. Ch? ??t 100%
sau khi ??ng k? file Project v? publish th?nh c?ng.

## Lu?ng backend v? code ch?nh

1. `upload_document()` trong [api/documents.py](../api/documents.py) ki?m tra lo?i
   file, quy?n chat/Project, ghi file r?i t?o `_document_upload_events()`.
2. `_document_upload_events()` t?o/c?p nh?t chat v? ??c generator
   `iter_document_ingestion()` trong [rag.py](../services/documents/rag.py).
3. `iter_document_ingestion()` yield tr??c m?i c?ng ?o?n: ??c n?i dung, chia chunk,
   t?m t?t, embedding/ghi Chroma. Sau m?i batch ghi th?nh c?ng, yield th?m ti?n ??
   batch. Khi h?t generator, k?t qu? cu?i n?m ? `StopIteration.value`.
4. API b?c c?c c?p nh?t th?nh `upload_progress`, r?i ??ng k? file Project v? g?i
   `publish_document()` khi t?m t?t ho?n ch?nh. API yield ??ng m?t k?t qu? cu?i:
   `upload_complete`, `upload_partial` ho?c `upload_error`.
5. `_DocumentUploadResponse`, m?t l?p ng?n k? th?a `StreamingResponse`, chuy?n
   dictionary th?nh SSE v? b?o ??m ??ng generator khi ho?n t?t ho?c m?t k?t n?i.
   Starlette ??c generator ??ng b? trong threadpool; kh?ng c?n queue, writer,
   callback ti?n ?? ho?c task n?n ri?ng.

API ??c tr??c s? ki?n ??u ti?n trong threadpool ?? generator ?? b?t ??u v? c?
th? ???c ??ng/d?n k? c? khi g?i HTTP header th?t b?i. K?t qu? ??u ti?n ???c g?i
l?i c?ng c?c s? ki?n c?n l?i qua `itertools.chain`.

`document_progress()` trong [rag.py](../services/documents/rag.py) ch? t?o dictionary
stage/percent v? t?nh ph?n tr?m batch; n? kh?ng g?i d? li?u. `add_document_to_rag()`
??c h?t generator v? tr? dictionary ?? gi? giao di?n Python cho c?c caller c?,
bao g?m [b? ??nh gi?](../evaluation/rag_tradeoff/pipelines.py).

Reader/OCR v? chunking ? [rag_helpers.py](../services/documents/rag_helpers.py);
pipeline t?m t?t ? [summarization.py](../services/documents/summarization.py) v?
checkpoint ? [summary_jobs.py](../services/documents/summary_jobs.py) gi? logic c?.

## API, c?u h?nh v? giao di?n

`POST /api/upload` gi? c?c tr??ng multipart `file`, `thread_id`, `is_temporary`,
`project_id`. T?i li?u ???c ch?p nh?n lu?n tr? SSE HTTP 200, kh?ng c?n header
Accept. Upload ?nh v? l?i tr??c khi m? stream v?n tr? JSON.

| S? ki?n | N?i dung |
|---|---|
| `upload_progress` | `document_id`, `stage`, `percent`; batch c? th?m `completed_batches`, `total_batches` |
| `upload_complete` | `success: true`, `source`, `document_id`, `message` |
| `upload_partial` | Payload th?nh c?ng v?i `status: partial`, ch?a publish |
| `upload_error` | `success: false`, `document_id`, `message` |

M?i frame l? `data: <JSON>` k?t th?c b?ng hai k? t? xu?ng d?ng. Response d?ng
`Content-Type: text/event-stream`, `Cache-Control: private, no-store` v?
`X-Accel-Buffering: no`. Partial/l?i sau khi m? stream n?m trong s? ki?n k?t th?c,
kh?ng ??i HTTP status.

[config.py](../config.py) ??nh ngh?a `UPLOAD_PROGRESS_STAGES`: reading 5?19,
splitting 20?29, summarizing 30?79, indexing 80?94, finalizing 95?99. Batch ???c
t?nh trong kho?ng 80?94 theo t? l? s? l?n ghi Chroma th?nh c?ng. M?t batch c? th?
ch?a c? chunk v? summary. `UPLOAD_PROGRESS_INTERVAL_MS=500` v?
`UPLOAD_PROGRESS_TIME_SECONDS=45` ?i?u khi?n hi?u ?ng FE, kh?ng d? ?o?n th?i gian
ho?n t?t. C?u h?nh heartbeat ?? ???c b? c?ng c? ch? queue/task n?n.

`home()` trong [api/pages.py](../api/pages.py) truy?n c?u h?nh qua
[index.html](../templates/index.html). [chat.js](../static/js/chat.js) g?i file v?
??c k?t qu? qua `readResponse()` c?a [upload-progress.js](../static/js/upload-progress.js).
`createProgress()`, `updateProgress()`, `finishProgress()` qu?n l? card, t?ng % trong
tr?n stage v? d?n timer. K?t qu? upload ???c hi?n th? tr??c hook c?p nh?t Notion.
Style ? [components.css](../static/css/components.css); b?n d?ch t?i
[messages.po](../locales/vi/LC_MESSAGES/messages.po).

## L?i, partial v? ng?t k?t n?i

`_upload_failure()` trong API d?n vector, summary job, b?n ghi Project v? file theo
c?c b??c ?? ho?n th?nh. `RagCleanupError` ho?c rollback l?i khi?n file ???c gi?
?? d?n l?i, theo quy t?c hi?n c?.

N?u h?t quota d?n t?i partial, gi? file/chunks/pending summary/checkpoint ?? ti?p
t?c b?ng tool t?m t?t c?. Kh?ng publish, kh?ng n?ng thanh ti?n ?? th?nh 100%.

Kh?c v?i b?n queue tr??c ??y, kh?ng ti?p t?c ch?y to?n b? t?c v? n?n sau khi m?t
k?t n?i. Response ch? b??c ??ng b? ?ang ch?y k?t th?c, ??ng generator ? ranh gi?i
yield, r?i d?n d? li?u ch?a ho?n t?t. `iter_document_ingestion()` x? l?
`GeneratorExit` ?? rollback ghi d?; API x? l? ph?n file/??ng k? Project c?n l?i.
N?u ?? ho?n t?t th?nh c?ng ho?c partial th? vi?c ??ng stream kh?ng x?a d? li?u ??.
`CancelScope(shield=True)` ch? b?o v? b??c ??ng/d?n kh?i b? ng?t gi?a ch?ng.

## Ph?n quy?n v? DB

Quy?n ki?m tra tr??c stream qua `_can_access_conversation()` t?i
[api/dependencies.py](../api/dependencies.py) v? quy?n s?a Project t?i
[storage/projects.py](../storage/projects.py).

- Chat c? nh?n c?a An: B?nh d?ng c?ng thread_id v?n b? t? ch?i tr??c khi ghi file
  v? m? stream. Ti?n ?? ch? ?i theo response c?a ng??i upload.
- Project d?ng chung: An c? quy?n s?a ???c upload; B?nh ch? c? quy?n xem kh?ng
  ???c upload v? kh?ng t? nh?n ti?n ?? c?a An. Quy?n ??c sau publish theo Project.
- Guest/chat t?m v? upload ?nh gi? c?c quy t?c hi?n c?.

Kh?ng th?m collection, c?t, metadata, kh?a, r?ng bu?c ho?c index. Kh?ng c?n
migration hay x? l? l?i d? li?u c?. Kh?ng l?u ti?n ?? v?o DB.

## Ki?m tra v? gi?i h?n

[Test ti?n ??](../tests/test_upload_progress.py): `RagGeneratorTests` ki?m tra yield,
batch, l?i, ??ng sau batch v? wrapper tr? dictionary. `UploadProgressTests` ki?m
tra stream, partial, quy?n, ??ng k?/publish/rollback, c? l?p hai upload, ??ng tr??c
b??c ti?p theo, l?i g?i HTTP v? ng?t k?t n?i trong l?c x? l? m?t b??c.
[Node harness](../tests/upload_progress_frontend.cjs) ki?m tra module FE th?c v?i
DOM/th?i gian gi?, SSE chia nh?, JSON l?i v? hook Notion.

C?c test [RAG](../tests/test_rag_pipeline.py),
[resume](../tests/test_upload_summary_resume.py),
[assets](../tests/test_frontend_assets.py), [i18n](../tests/test_i18n.py),
[?nh](../tests/test_image_tools.py), [stream ?nh](../tests/test_image_stream.py),
[t?m t?t](../tests/test_summary_pipeline.py), [Project](../tests/test_projects.py),
[upload resolution](../tests/test_upload_resolution.py) ki?m tra h?i quy.
`upload_result()` trong [rag_support.py](../tests/rag_support.py) ??c h?t SSE trong
c?ng event loop v? chu?n h?a k?t qu? nghi?p v? cho c?c assertion ingestion c?;
status trong helper kh?ng ph?i HTTP status th?c t? c?a stream.

K?t qu? ng?y 12/12/2026: **145 test th?nh c?ng**, d?ng dependency c? s?n trong
`.cache/rag-test-venv` v? `PYTHONPATH=.cache/socketio-deps`.

```powershell
$env:TESTING='true'
$env:LANGSMITH_TRACING='false'
$env:LANGCHAIN_TRACING_V2='false'
python -B -m unittest tests.test_upload_progress tests.test_rag_pipeline tests.test_upload_summary_resume tests.test_frontend_assets tests.test_i18n tests.test_image_tools tests.test_image_stream tests.test_summary_pipeline tests.test_projects tests.test_upload_resolution
node --check static/js/upload-progress.js
node --check static/js/chat.js
node tests/upload_progress_frontend.cjs
git diff --check
```

C?c test d?ng mock/in-memory, kh?ng ghi database ?ng d?ng ho?c g?i d?ch v? LLM/OCR
b?n ngo?i. Ch?a x?c minh tr?nh duy?t v? to?n b? d?ch v? th?t. Kh?ng ph?t heartbeat
trong khi m?t c?ng ?o?n ?ang ch?n; proxy c?n cho ph?p th?i gian ch? ph? h?p v?i
c?ng ?o?n d?i. Ph?n tr?m trong stage l? ??c l??ng. Kh?ng t? kh?i ph?c ti?n ?? sau
reload ho?c server kh?i ??ng l?i; kh?ng t? upload l?i khi m?t k?t n?i.
