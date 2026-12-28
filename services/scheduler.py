"""后台定时：APScheduler 在应用内按计划执行 Agent 任务；同一任务禁止并发重跑。

- 间隔模式：每 N 分钟一次
- 每日模式：每天固定时刻（cron）
- 手动模式：只允许在界面点「立即运行」
程序关闭时调度器随进程退出，任务自然停止。
"""
import threading

import db
from services import agent

try:
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger
    APS_OK = True
except ImportError:  # 未安装 apscheduler 时不影响主程序启动
    BackgroundScheduler = None
    CronTrigger = None
    IntervalTrigger = None
    APS_OK = False

_scheduler = None
_scheduler_lock = threading.Lock()
_running = set()
_running_lock = threading.Lock()


def _job_id(task_id):
    return f"agent-task-{task_id}"


def get_scheduler():
    global _scheduler
    if not APS_OK:
        return None
    with _scheduler_lock:
        if _scheduler is None:
            _scheduler = BackgroundScheduler(
                timezone="Asia/Shanghai",
                job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300},
            )
    return _scheduler


def start_scheduler():
    scheduler = get_scheduler()
    if scheduler is None:
        print("[scheduler] 未安装 apscheduler，定时任务不可用（pip install apscheduler）")
        return None
    if not scheduler.running:
        scheduler.start()
    sync_all()
    return scheduler


def shutdown_scheduler():
    scheduler = get_scheduler()
    if scheduler and scheduler.running:
        scheduler.shutdown(wait=False)


def is_busy(task_id):
    with _running_lock:
        return int(task_id) in _running


def _parse_daily(text):
    try:
        hour, minute = str(text or "08:00").strip().split(":")[:2]
        hour, minute = int(hour), int(minute)
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except (TypeError, ValueError):
        pass
    return 8, 0


def _run_job(task_id, trigger_type):
    conn = db.get_conn()
    try:
        task = db.get_agent_task(conn, task_id)
    finally:
        conn.close()
    if not task:
        remove_task_job(task_id)
        return
    execute_task(task, trigger_type)


def execute_task(task, trigger_type="manual"):
    """线程内执行；已经在跑则直接返回 False（不并发）。"""
    task_id = int(task["id"])
    with _running_lock:
        if task_id in _running:
            return False
        _running.add(task_id)
    try:
        if agent.has_running_run(task_id):
            return False
        agent.run_task(task, trigger_type)
        return True
    finally:
        with _running_lock:
            _running.discard(task_id)


def run_now(task_id):
    conn = db.get_conn()
    try:
        task = db.get_agent_task(conn, task_id)
    finally:
        conn.close()
    if not task:
        return {"ok": False, "message": "任务不存在"}
    if is_busy(task_id) or agent.has_running_run(task_id):
        return {"ok": False, "busy": True, "message": "该任务正在运行，不能重复启动"}
    threading.Thread(target=execute_task, args=(task, "manual"), daemon=True).start()
    return {"ok": True, "message": "任务已在后台启动，可在此页查看实时日志"}


def sync_task(task):
    scheduler = get_scheduler()
    if scheduler is None:
        return None
    task_id = int(task["id"])
    job_id = _job_id(task_id)
    existing = scheduler.get_job(job_id)
    enabled = str(task.get("enabled") or "0") == "1"
    mode = (task.get("schedule_mode") or "manual").strip()
    if not enabled or mode not in ("interval", "daily"):
        if existing:
            scheduler.remove_job(job_id)
        return None
    if mode == "interval":
        try:
            minutes = max(1, int(task.get("interval_minutes") or 60))
        except (TypeError, ValueError):
            minutes = 60
        trigger = IntervalTrigger(minutes=minutes)
    else:
        hour, minute = _parse_daily(task.get("daily_time"))
        trigger = CronTrigger(hour=hour, minute=minute)
    return scheduler.add_job(
        _run_job, trigger=trigger, args=[task_id, "schedule"], id=job_id,
        name=f"Agent 任务：{task.get('name') or task_id}", replace_existing=True,
    )


def remove_task_job(task_id):
    scheduler = get_scheduler()
    if scheduler is None:
        return
    job = scheduler.get_job(_job_id(task_id))
    if job:
        scheduler.remove_job(_job_id(task_id))


def sync_all():
    """按数据库中的任务配置重建定时作业。"""
    scheduler = get_scheduler()
    if scheduler is None:
        return
    conn = db.get_conn()
    try:
        tasks = [dict(row) for row in conn.execute("SELECT * FROM agent_tasks")]
    finally:
        conn.close()
    keep = set()
    for task in tasks:
        job = sync_task(task)
        if job:
            keep.add(_job_id(task["id"]))
    for job in scheduler.get_jobs():
        if str(job.id).startswith("agent-task-") and job.id not in keep:
            scheduler.remove_job(job.id)


def next_run_map():
    """任务 id → 下次运行时间字符串。"""
    scheduler = get_scheduler()
    result = {}
    if scheduler is None:
        return result
    for job in scheduler.get_jobs():
        if not str(job.id).startswith("agent-task-"):
            continue
        try:
            task_id = int(str(job.id).rsplit("-", 1)[-1])
        except ValueError:
            continue
        next_time = getattr(job, "next_run_time", None)
        result[task_id] = next_time.strftime("%Y-%m-%d %H:%M:%S") if next_time else ""
    return result
