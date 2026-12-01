import asyncio

# 全局任务互斥锁：所有任务（定时/手动/封禁/排行）必须持有此锁才能执行
# 独立存放，避免循环导入
TASK_RUNNING_LOCK = asyncio.Lock()