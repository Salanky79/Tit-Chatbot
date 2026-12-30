"""Render the upload guide's diagrams; this script does not run application code."""

from pathlib import Path
import os

ROOT = Path(__file__).resolve().parents[3]
os.environ.setdefault("MPLCONFIGDIR", str(ROOT / ".cache" / "diagram-matplotlib"))

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "svg.fonttype": "path",
    "svg.hashsalt": "tit-upload-guide",
})

OUT = Path(__file__).resolve().parent
PREVIEWS = ROOT / ".cache" / "upload-flow-previews"
COLORS = {
    "api": ("#eff6ff", "#2563eb"),
    "worker": ("#faf5ff", "#7c3aed"),
    "redis": ("#fff7ed", "#ea580c"),
    "mongo": ("#ecfeff", "#0891b2"),
    "chroma": ("#ecfdf5", "#059669"),
    "file": ("#fffbeb", "#b45309"),
    "plain": ("#f8fafc", "#64748b"),
}


def canvas(title, subtitle, height=10):
    fig, ax = plt.subplots(figsize=(16, height), dpi=110)
    fig.patch.set_facecolor("white")
    fig.subplots_adjust(left=0.015, right=0.985, top=0.98, bottom=0.025)
    ax.set(xlim=(0, 16), ylim=(0, height))
    ax.axis("off")
    ax.text(0.4, height - 0.35, title, fontsize=21, weight="bold", color="#0f172a", va="top")
    ax.text(0.4, height - 0.86, subtitle, fontsize=11.5, color="#475569", va="top")
    return fig, ax


def node(ax, x, y, w, h, title, body="", kind="plain", title_size=13, body_size=11):
    fill, border = COLORS[kind]
    patch = FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.035,rounding_size=0.12",
                          linewidth=1.6, edgecolor=border, facecolor=fill, zorder=3)
    ax.add_patch(patch)
    if body:
        ax.text(x + w / 2, y + h - 0.25, title, fontsize=title_size, weight="bold",
                ha="center", va="top", color=border, zorder=4)
        ax.text(x + w / 2, y + (h - 0.48) / 2, body, fontsize=body_size,
                ha="center", va="center", color="#1e293b", linespacing=1.45, zorder=4)
    else:
        ax.text(x + w / 2, y + h / 2, title, fontsize=title_size, weight="bold",
                ha="center", va="center", color=border, zorder=4)
    return patch


def label(ax, x, y, text, color="#334155", size=10.5, align="center"):
    ax.text(x, y, text, fontsize=size, color=color, ha=align, va="center", zorder=8,
            bbox={"facecolor": "white", "edgecolor": "none", "pad": 2.2, "alpha": 0.97})


def arrow(ax, points, color="#64748b", dashed=False, width=1.6):
    style = "--" if dashed else "-"
    for start, end in zip(points[:-2], points[1:-1]):
        ax.plot([start[0], end[0]], [start[1], end[1]], color=color,
                linestyle=style, linewidth=width, zorder=2)
    ax.add_patch(FancyArrowPatch(points[-2], points[-1], arrowstyle="-|>",
                                mutation_scale=15, linewidth=width, color=color,
                                linestyle=style, shrinkA=0, shrinkB=2, zorder=2))


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    PREVIEWS.mkdir(parents=True, exist_ok=True)
    svg_path = OUT / f"{name}.svg"
    fig.savefig(svg_path, metadata={"Date": None, "Creator": "Tit upload guide"})
    svg_text = svg_path.read_text(encoding="utf-8")
    svg_path.write_text("\n".join(line.rstrip() for line in svg_text.splitlines()) + "\n",
                        encoding="utf-8", newline="\n")
    fig.savefig(PREVIEWS / f"{name}.png", dpi=110)
    plt.close(fig)
    print(f"Rendered {name}.svg")


def process_map():
    fig, ax = canvas("01 · Ai đang chạy ở đâu?", "Các ô là thành phần; mũi tên ghi cách giao tiếp. Pipeline upload RAG chạy trong worker.", 10.5)
    boundary = FancyBboxPatch((0.35, 3.15), 15.3, 5.3, boxstyle="round,pad=0.06,rounding_size=0.15",
                             facecolor="#fcfcfd", edgecolor="#cbd5e1", linewidth=1.2, linestyle="--", zorder=0)
    ax.add_patch(boundary)
    label(ax, 8, 8.22, "DOCKER TRÊN MÁY BẠN · 4 service: api, worker, redis, chroma", size=11)
    node(ax, 5.8, 8.78, 4.4, 0.55, "Trình duyệt", title_size=13)
    node(ax, 0.8, 6.35, 4.2, 1.42, "FastAPI · service api", "Nhận file, tạo job, gửi task\nGiữ kết nối SSE · cổng 8080", "api")
    node(ax, 5.9, 6.35, 4.2, 1.42, "Redis · service redis", "DB 0: task + mốc tiến trình\nDB 1: kết quả Celery · cổng 6379", "redis")
    node(ax, 11.0, 6.35, 4.2, 1.42, "Celery · service worker", "Process con chạy ingestion RAG\nBeat lên lịch việc phục hồi", "worker")
    node(ax, 0.8, 3.65, 4.2, 1.35, "Thư mục uploads dùng chung", "API ghi byte file\nWorker đọc cùng file trên ổ đĩa", "file")
    node(ax, 11.0, 3.65, 4.2, 1.35, "Chroma · service chroma", "Server lưu và truy vấn vector\nNhận HTTP ở cổng 8000", "chroma")
    node(ax, 5.8, 0.78, 4.4, 1.45, "MongoDB hiện tại · Atlas", "job_reloading: job / trạng thái / result\nsummary_jobs + checkpoints", "mongo", body_size=10.5)
    node(ax, 11.0, 0.78, 4.2, 1.45, "Dịch vụ LLM bên ngoài", "Worker gọi model tóm tắt\nqua HTTPS", "plain")
    arrow(ax, [(6.6, 8.78), (6.6, 8.55), (2.2, 8.55), (2.2, 7.77)], COLORS["api"][1])
    label(ax, 3.5, 8.57, "HTTP upload")
    arrow(ax, [(3.8, 7.77), (3.8, 8.0), (9.4, 8.0), (9.4, 8.78)], COLORS["api"][1])
    label(ax, 7.8, 8.0, "HTTP SSE")
    arrow(ax, [(5.04, 7.38), (5.86, 7.38)], COLORS["redis"][1])
    label(ax, 5.45, 7.64, "send_task", size=9)
    arrow(ax, [(10.14, 7.38), (10.96, 7.38)], COLORS["redis"][1])
    label(ax, 10.55, 7.64, "nhận task", size=9)
    arrow(ax, [(11.0, 6.72), (10.14, 6.72)], COLORS["worker"][1])
    label(ax, 10.55, 6.46, "XADD", size=9)
    arrow(ax, [(5.9, 6.72), (5.04, 6.72)], COLORS["api"][1], dashed=True)
    label(ax, 5.45, 6.46, "XREAD trả mốc", size=8.5)
    arrow(ax, [(2.9, 6.35), (2.9, 5.04)], COLORS["file"][1])
    label(ax, 2.9, 5.66, "API ghi file")
    arrow(ax, [(5.04, 4.25), (5.25, 4.25), (5.25, 5.4), (11.6, 5.4), (11.6, 6.31)], COLORS["file"][1], dashed=True)
    label(ax, 7.9, 5.4, "Worker đọc file qua mount chung")
    arrow(ax, [(13.3, 6.35), (13.3, 5.04)], COLORS["chroma"][1])
    label(ax, 13.3, 5.73, "HTTP · upsert vector")
    arrow(ax, [(4.7, 6.35), (5.5, 5.9), (5.5, 2.75), (6.8, 2.75), (6.8, 2.27)], COLORS["mongo"][1])
    label(ax, 5.5, 3.23, "API: tạo job / đọc result", size=9.5)
    arrow(ax, [(11.0, 6.35), (10.5, 5.9), (10.5, 2.75), (9.2, 2.75), (9.2, 2.27)], COLORS["mongo"][1])
    label(ax, 10.5, 3.23, "Worker: claim / lease / result", size=9.5)
    arrow(ax, [(15.2, 6.45), (15.8, 6.45), (15.8, 1.5), (15.24, 1.5)], "#64748b", dashed=True)
    label(ax, 15.65, 3.05, "HTTPS", size=9)
    label(ax, 8, 0.22, "MongoDB/LLM dùng kết nối hiện tại bên ngoài Compose. API cũng gọi Chroma khi chat truy vấn tài liệu.", size=10)
    save(fig, "01-process-map")


def redis_layout():
    fig, ax = canvas("02 · Bên trong một Redis có gì?", "Queue, tên task, stream tiến trình và database là bốn khái niệm khác nhau.", 10)
    node(ax, 0.6, 1.0, 8.9, 7.6, "", kind="redis")
    node(ax, 10.0, 1.0, 5.4, 7.6, "", kind="plain")
    ax.text(5.05, 8.28, "DB 0 · broker + tiến trình", fontsize=16, weight="bold",
            ha="center", va="center", color=COLORS["redis"][1], zorder=5)
    ax.text(12.7, 8.28, "DB 1 · result backend", fontsize=16, weight="bold",
            ha="center", va="center", color=COLORS["plain"][1], zorder=5)
    label(ax, 5.05, 7.82, "CELERY_BROKER_URL → redis://redis:6379/0", size=11)
    node(ax, 1.05, 6.05, 8.0, 1.35, "Queue: uploads", "Task: uploads.ingest | args: [doc-01] | task_id: run-01\nCelery/Kombu ghi và nhận bản tin ở đây", "redis", body_size=11)
    node(ax, 1.05, 4.35, 8.0, 1.35, "Queue: maintenance", "Task: uploads.recover | do Beat gửi theo lịch\nKiểm tra job MongoDB, không phải một pipeline RAG khác", "redis", body_size=11)
    node(ax, 1.05, 1.5, 8.0, 2.45, "Stream: uploads:progress:doc-01:run-01", "Entry 1 → stage: extracting, percent: 10\nEntry 2 → stage: summarizing, percent: 30\nEntry 3 → finished: true\nWorker XADD · API XREAD cùng key", "worker", title_size=12.5, body_size=11)
    label(ax, 12.7, 7.82, "CELERY_RESULT_BACKEND → /1", size=10.5)
    node(ax, 10.4, 4.0, 4.6, 3.35, "Kết quả theo task ID", "Key ví dụ:\ncelery-task-meta-run-01\n\nstatus: SUCCESS\nresult: {success: true,\nstatus: completed, ...}", "plain", body_size=11)
    label(ax, 12.7, 3.2, "Celery tự ghi giá trị task trả về", size=10.5)
    label(ax, 12.7, 2.6, "Nhánh SSE không đọc result ở DB 1", size=10)
    label(ax, 12.7, 1.95, "SUCCESS của Celery khác với\nstatus nghiệp vụ của upload", size=10.5)
    label(ax, 8, 0.38, "Minh họa các dữ liệu liên quan. Redis còn metadata nội bộ khác; stream tiến trình không sửa bản tin trong queue uploads.", size=10)
    save(fig, "02-redis-layout")


def sequence():
    fig, ax = canvas("03 · Một file đi qua hệ thống theo thời gian", "Ví dụ An gửi cv.pdf · document_id = doc-01 · celery_task_id = run-01. Các mốc là một lịch xen kẽ minh họa.", 12.7)
    lanes = [(1.5, "Trình duyệt", "plain"), (4.6, "FastAPI", "api"), (7.7, "Redis", "redis"),
             (10.8, "Worker RAG", "worker"), (14.1, "MongoDB", "mongo")]
    for x, title, kind in lanes:
        node(ax, x-1.2, 10.9, 2.4, 0.6, title, kind=kind, title_size=12)
        ax.plot([x,x], [0.65,10.85], color="#cbd5e1", linestyle="--", linewidth=1, zorder=0)

    def msg(x1, x2, y, text, kind="plain", dashed=False):
        arrow(ax, [(x1,y),(x2,y)], COLORS[kind][1], dashed=dashed)
        label(ax, (x1+x2)/2, y+0.17, text, size=10)

    msg(1.5,4.6,10.35,"1. POST file + Accept SSE", "api")
    label(ax,4.6,9.8,"2. Lưu byte vào uploads",size=10)
    msg(4.6,14.1,9.25,"3. Tạo job queued, file_path, doc-01 / run-01", "mongo")
    msg(4.6,7.7,8.6,"4. send_task → queue uploads", "redis")
    msg(7.7,10.8,7.95,"5. Nhận uploads.ingest(doc-01)", "worker")
    msg(10.8,14.1,7.3,"6. claim → running + token/lease", "mongo")
    msg(4.6,7.7,6.65,"7. XREAD chờ key tiến trình", "api", True)
    msg(10.8,7.7,6.0,"8. XADD summarizing 30%", "worker")
    msg(7.7,4.6,5.35,"9. Trả sự kiện cho XREAD", "redis")
    msg(4.6,1.5,4.7,"10. yield SSE 30%", "api")
    label(ax,10.8,4.1,"RAG tiếp tục: summary, embedding, Chroma",size=10)
    msg(10.8,14.1,3.45,"11. finish_upload: completed + result", "mongo")
    msg(10.8,7.7,2.8,"12. XADD finished: true", "worker")
    msg(7.7,4.6,2.15,"13. XREAD lượt sau nhận finished", "redis")
    msg(4.6,14.1,1.5,"14. get_upload() lấy kết quả cuối", "mongo")
    msg(4.6,1.5,0.85,"15. SSE result 100%, kết thúc", "api")
    label(ax,8,0.24,"API và worker chạy song song. Hình chỉ vẽ một mốc tiến trình; đường lưu result Celery DB 1 ở hình 04.",size=10)
    save(fig, "03-upload-sequence")


def result_paths():
    fig, ax = canvas("04 · Hoàn tất: hai đường kết quả riêng", "Luồng SSE lấy result cuối từ MongoDB. Redis DB 1 lưu kết quả kỹ thuật của Celery.", 11)
    node(ax,4.7,8.3,6.6,1.35,"Worker hoàn tất nhánh thành công", "publish_document: ready=True ở Chroma\nfinish_upload: completed + result vào MongoDB", "worker", body_size=11.5)
    node(ax,0.8,6.2,5.4,1.35,"Redis DB 0 · stream tiến trình", "publish_progress(job, {finished: true})\nChỉ là tín hiệu kết thúc", "redis", body_size=11.5)
    node(ax,9.8,6.2,5.4,1.35,"Trả response cho Celery", "process_upload() → ingest_upload()\nHàm task trả response đã có", "worker", body_size=11.5)
    arrow(ax,[(5.7,8.3),(5.7,7.9),(3.5,7.9),(3.5,7.59)],COLORS["redis"][1])
    arrow(ax,[(10.3,8.3),(10.3,7.9),(12.5,7.9),(12.5,7.59)],COLORS["worker"][1])
    node(ax,0.8,3.7,5.4,1.75,"FastAPI · stream_upload()", "XREAD nhận finished\nget_upload() đọc MongoDB\nyield sse({result: ...})", "api", body_size=11.5)
    arrow(ax,[(3.5,6.2),(3.5,5.49)],COLORS["redis"][1])
    node(ax,6.75,3.9,2.5,1.35,"MongoDB", "Job có result\nđã chốt", "mongo", title_size=12, body_size=11)
    arrow(ax,[(6.2,4.5),(6.71,4.5)],COLORS["mongo"][1],True)
    label(ax,7.9,3.45,"Nguồn result SSE",size=10)
    node(ax,9.8,4.1,5.4,1.35,"Redis DB 1 · result backend", "Celery mark_as_done → store_result\nLưu theo celery_task_id", "plain",body_size=11.5)
    arrow(ax,[(12.5,6.2),(12.5,5.49)],COLORS["worker"][1])
    node(ax,0.8,1.35,5.4,1.3,"Trình duyệt", "Nhận result cuối qua SSE\nLuồng upload kết thúc", "plain",body_size=11.5)
    arrow(ax,[(3.5,3.7),(3.5,2.69)],COLORS["api"][1])
    node(ax,9.8,1.35,5.4,1.95,"API chỉ dùng ở nhánh chờ JSON", "wait_upload(): AsyncResult.get()\nSau đó đọc lại result MongoDB\nTrả JSON cho trình duyệt", "api", body_size=11)
    arrow(ax,[(12.5,4.1),(12.5,3.34)],COLORS["plain"][1],True)
    label(ax,8,0.55,"Hai nhánh HTTP là lựa chọn theo request; không phải SSE nhận xong rồi chuyển tiếp sang nhánh JSON.",size=10.5)
    save(fig, "04-result-paths")


def idempotency():
    fig, ax = canvas("05 · Gửi lại cùng file: có tạo thêm RAG không?", "Ví dụ cùng tài khoản An, cùng chat/project, cùng filename và cùng byte file.", 10)
    node(ax,2.9,7.65,10.2,0.9,"Danh tính: user + chat + project + filename + SHA-256",kind="api",title_size=14)
    node(ax,5.7,5.95,4.6,1.0,"submit_upload()", "Tìm job còn hiệu lực trong MongoDB", "mongo", title_size=13, body_size=11)
    arrow(ax,[(8,7.65),(8,6.99)],COLORS["mongo"][1])
    xs=[0.5,4.45,8.4,12.35]
    titles=["Không có job", "queued / running hợp lệ", "completed có result", "Job được phép retry"]
    bodies=[
        "Lưu file, tạo job mới\ndocument_id = doc-01\ncelery_task_id = run-01\nGửi task xử lý",
        "Dùng lại cùng job\nqueued: xét có cần gửi\nrunning: tiếp tục theo dõi\nKhông tạo tài liệu thứ hai",
        "Trả JSON kết quả cũ\nGiữ document_id\nKhông gọi lại RAG\nKhông gửi lại task",
        "error / partial / interrupted\nhoặc running hết lease\nGiữ doc-01, đổi run-02\nGửi một lần xử lý mới",
    ]
    kinds=["file","worker","chroma","redis"]
    for x,title,body,kind in zip(xs,titles,bodies,kinds):
        node(ax,x,2.35,3.15,2.65,title,body,kind,title_size=10.5,body_size=10.5)
        cx=x+1.575
        arrow(ax,[(8,5.95),(8,5.45),(cx,5.45),(cx,5.04)],COLORS[kind][1])
    node(ax,0.9,0.65,14.2,0.95,"Retry có thể tính lại embedding; Chroma upsert cùng ID giúp tránh nhân đôi bản ghi.",kind="plain",title_size=12)
    label(ax,8,1.9,"Khác user/chat/project/tên file/byte → có thể là danh tính upload khác.",size=11)
    save(fig, "05-idempotency")


if __name__ == "__main__":
    for draw in (process_map, redis_layout, sequence, result_paths, idempotency):
        draw()
