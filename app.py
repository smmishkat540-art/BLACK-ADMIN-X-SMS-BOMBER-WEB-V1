import asyncio
import subprocess
import os
import signal
import psutil
import time
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI()
templates = Jinja2Templates(directory="templates")

# Global process controller
class ProcessManager:
    def __init__(self):
        self.proc = None
        self.status = "Stopped"
        self.start_time = None

    async def start(self, target_number, ws_manager):
        if self.proc and self.proc.poll() is None:
            return "Already running"

        # Command to run the script
        # We use stdbuf to disable buffering so logs appear instantly
        cmd = ["python3", "-u", "bom.py"]
        
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            preexec_fn=os.setsid if os.name != 'nt' else None
        )
        
        self.status = "Running"
        self.start_time = time.time()

        # Step 2: Automated Flow
        # Send number -> Send 2 -> Enter
        try:
            self.proc.stdin.write(f"{target_number}\n")
            self.proc.stdin.flush()
            await asyncio.sleep(0.5)
            self.proc.stdin.write("2\n")
            self.proc.stdin.flush()
        except Exception as e:
            await ws_manager.broadcast(f"Error sending inputs: {e}")

        # Stream logs
        asyncio.create_task(self.stream_logs(ws_manager))

    async def stream_logs(self, ws_manager):
        while self.proc and self.proc.poll() is None:
            line = self.proc.stdout.readline()
            if line:
                await ws_manager.broadcast(line.strip())
            await asyncio.sleep(0.01)
        
        self.status = "Stopped"
        await ws_manager.broadcast("--- Script Execution Finished ---")

    def stop(self):
        if self.proc:
            if os.name == 'nt':
                self.proc.terminate()
            else:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
            self.proc = None
            self.status = "Stopped"
            return True
        return False

class ConnectionManager:
    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, websocket: WebSocket):
        await websocket.accept()
        self.active_connections.append(websocket)

    def disconnect(self, websocket: WebSocket):
        self.active_connections.remove(websocket)

    async def broadcast(self, message: str):
        for connection in self.active_connections:
            try:
                await connection.send_json({"type": "log", "data": message})
            except:
                pass

manager = ConnectionManager()
bom_process = ProcessManager()

@app.get("/")
async def get(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            # Keep connection alive and send system stats
            cpu = psutil.cpu_percent()
            ram = psutil.virtual_memory().percent
            uptime = "0s"
            if bom_process.start_time and bom_process.status == "Running":
                uptime = f"{int(time.time() - bom_process.start_time)}s"
            
            await websocket.send_json({
                "type": "stats",
                "cpu": cpu,
                "ram": ram,
                "status": bom_process.status,
                "uptime": uptime
            })
            await asyncio.sleep(1)
    except WebSocketDisconnect:
        manager.disconnect(websocket)

class StartRequest(BaseModel):
    number: str

@app.post("/start")
async def start_script(data: StartRequest):
    await bom_process.start(data.number, manager)
    return {"status": "success"}

@app.post("/stop")
async def stop_script():
    bom_process.stop()
    return {"status": "stopped"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
