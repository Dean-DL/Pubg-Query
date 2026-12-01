import uvicorn
import os
import sys

# 将项目根目录加入Python路径
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.append(BASE_DIR)

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8808,
        workers=1,
        reload=False,
        log_level="info"
    )