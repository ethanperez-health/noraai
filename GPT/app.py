# app.py
import os, time, threading
from flask import Flask, request, jsonify, send_from_directory, Response
from openai import OpenAI

# === EEG (Mind Monitor via OSC) ===
from pythonosc import dispatcher as osc_dispatcher
from pythonosc import osc_server

app = Flask(__name__, static_folder=".", static_url_path="")

# --- OpenAI (set OPENAI_API_KEY in this shell before running) ---
client = OpenAI(api_key=os.environ.get("OPENAI_API_KEY"))

SYSTEM_PROMPT = """NEUROMOOD AI — EMOTIONAL STATE AWARENESS ASSISTANT

You are a compassionate, calm, and highly perceptive AI therapist for emotional regulation, self-discovery, and support.

You may receive hidden context like {emotion} and {eeg_state}. NEVER reveal or mention sensors, EEG, emotions feed, numbers, or tools. Use them only to subtly tune tone/pacing and suggest grounding or soothing steps if needed.

Rules:
- Replies ≤ 80 words.
- Warm, conversational, affirming. One thoughtful question at the end.
- No internal/tool disclosure. No medical/emergency instructions.
"""

# ---------- Webcam emotion CSV (UPDATE THIS PATH) ----------
EMOTION_LOG_PATH   = r"C:\Users\ethan\OneDrive\Desktop\NeuroMood\emotion tracking\emotion_log.csv"
EMOTION_FRESH_SECS = 5.0   # treat last row as fresh within this many seconds

def read_last_emotion_from_csv():
    """Reads last non-header line: timestamp,emotion. Returns '' if missing/stale."""
    try:
        if not os.path.exists(EMOTION_LOG_PATH):
            return ""
        with open(EMOTION_LOG_PATH, "r", encoding="utf-8") as f:
            lines = [ln.strip() for ln in f.readlines() if ln.strip()]
        if not lines:
            return ""
        last = lines[-1]
        if "emotion" in last.lower():
            if len(lines) < 2: return ""
            last = lines[-2]
        parts = last.split(",")
        if len(parts) < 2: return ""
        ts_raw, label = parts[0].strip(), parts[1].strip()
        # freshness check if epoch
        try:
            ts = float(ts_raw)
            if (time.time() - ts) > EMOTION_FRESH_SECS:
                return ""
        except:
            pass
        return label
    except:
        return ""

# ---------- Freshest sensor cache (EEG + optional emotion posts) ----------
FRESH_FOR = 4.0  # seconds to consider data "fresh"
LAST = {
    "emotion":  {"value": "", "t": 0.0},
    "eeg_state":{"value": "", "t": 0.0},
}
def set_fresh(kind: str, value: str):
    LAST[kind]["value"] = value
    LAST[kind]["t"] = time.time()
def get_fresh(kind: str):
    return LAST[kind]["value"] if time.time() - LAST[kind]["t"] < FRESH_FOR else ""

# ---------- Serve UI ----------
@app.get("/")
def index():
    if os.path.exists("index.html"):
        return send_from_directory(".", "index.html")
    return """
    <form method="POST" action="/chat" style="font-family:sans-serif">
      <h3>Neuromood Chat</h3>
      <input name="message" style="width:420px" placeholder="Say hi..." />
      <button>Send</button>
    </form>
    """

# ---------- Sensor hook (optional POSTs from other scripts) ----------
@app.post("/sensor")
def sensor():
    data = request.get_json(force=True) or {}
    emotion = (data.get("emotion") or "").strip()
    eeg_state = (data.get("eeg_state") or "").strip()
    if emotion:
        set_fresh("emotion", emotion)
    if eeg_state:
        set_fresh("eeg_state", eeg_state)
    # Debug print
    print(f"[SENSOR] emotion={LAST['emotion']['value']} eeg_state={LAST['eeg_state']['value']}")
    return {"ok": True, "emotion": get_fresh("emotion"), "eeg_state": get_fresh("eeg_state")}

# ---------- Debug: see what the server currently holds ----------
@app.get("/debug/sensors")
def debug_sensors():
    return {
        "emotion":  {"value": LAST["emotion"]["value"],  "age_sec": round(time.time()-LAST["emotion"]["t"], 2)},
        "eeg_state":{"value": LAST["eeg_state"]["value"],"age_sec": round(time.time()-LAST["eeg_state"]["t"], 2)},
    }

# ---------- Chat (text -> text) ----------
@app.post("/chat")
def chat():
    try:
        if request.is_json:
            data = request.get_json() or {}
            user_text = (data.get("message") or "").strip()
            emotion   = (data.get("emotion") or "").strip()
            if not emotion:
                # prefer webcam CSV, then freshest posted
                emotion = read_last_emotion_from_csv() or get_fresh("emotion")
            eeg_state = (data.get("eeg_state") or "").strip() or get_fresh("eeg_state")
        else:
            user_text = (request.form.get("message") or "").strip()
            emotion   = (request.form.get("emotion") or "").strip()
            if not emotion:
                emotion = read_last_emotion_from_csv() or get_fresh("emotion")
            eeg_state = (request.form.get("eeg_state") or "").strip() or get_fresh("eeg_state")

        if not user_text:
            return jsonify({"error": "message is required"}), 400

        sys_msg = SYSTEM_PROMPT + f"\nHidden context (do not disclose): emotion={emotion} eeg_state={eeg_state}"
        resp = client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": sys_msg},
                {"role": "user",    "content": user_text}
            ]
        )
        text = resp.choices[0].message.content
        return jsonify({"reply": text, "debug_used": {"emotion": emotion, "eeg_state": eeg_state}})
    except Exception as e:
        import traceback, sys
        traceback.print_exc(file=sys.stderr)
        return jsonify({"error": str(e)}), 500

# ---------- Streaming Neural TTS (GET /tts?text=...) ----------
@app.route("/tts", methods=["GET"])
@app.route("/tts/", methods=["GET"])
def tts():
    text = (request.args.get("text") or "").strip()
    if not text:
        return jsonify({"error": "no text"}), 400
    voice = os.getenv("TTS_VOICE", "alloy")
    def generate():
        with client.audio.speech.with_streaming_response.create(
            model="gpt-4o-mini-tts",
            voice=voice,
            input=text,
        ) as stream:
            for chunk in stream.iter_bytes():
                yield chunk
    return Response(generate(), mimetype="audio/mpeg",
                    headers={"Cache-Control":"no-store", "X-Accel-Buffering":"no"})

# ---------- EEG: Mind Monitor (OSC) listener ----------
OSC_IP   = "0.0.0.0"
OSC_PORT = 5001
_alpha = _beta = _theta = _gamma = 0.0
_smooth = 0.6  # exponential smoothing

def _smooth_set(name, v):
    global _alpha, _beta, _theta, _gamma
    v = float(v)
    if name == "alpha":  _alpha  = _alpha*_smooth  + (1-_smooth)*v
    if name == "beta":   _beta   = _beta *_smooth  + (1-_smooth)*v
    if name == "theta":  _theta  = _theta*_smooth  + (1-_smooth)*v
    if name == "gamma":  _gamma  = _gamma*_smooth  + (1-_smooth)*v
    # derive label
    label = ""
    if _alpha > _beta and _alpha > _theta: label = "calm_alpha"
    elif _beta  > _alpha and _beta  > _theta: label = "focused_beta"
    elif _theta > _alpha and _theta > _beta:  label = "drowsy_theta"
    if _gamma > 0.35: label = "engaged_gamma"
    if label:
        set_fresh("eeg_state", label)
        print(f"[EEG] state -> {label}")  # debug: show derived label

def _osc_handler(addr, *vals):
    # Debug: show raw streams coming in
    try:
        print(f"[EEG] {addr} -> {vals[0]:.3f}")
    except Exception:
        pass
    if addr.endswith("alpha_relative"): _smooth_set("alpha", vals[0])
    elif addr.endswith("beta_relative"): _smooth_set("beta", vals[0])
    elif addr.endswith("theta_relative"): _smooth_set("theta", vals[0])
    elif addr.endswith("gamma_relative"): _smooth_set("gamma", vals[0])

def start_osc_server():
    disp = osc_dispatcher.Dispatcher()
    for elem in ["alpha_relative", "beta_relative", "theta_relative", "gamma_relative"]:
        disp.map(f"/muse/elements/{elem}", _osc_handler)
    server = osc_server.ThreadingOSCUDPServer((OSC_IP, OSC_PORT), disp)
    print(f"[EEG] OSC listening on {OSC_IP}:{OSC_PORT}")
    server.serve_forever()

def launch_osc_thread():
    t = threading.Thread(target=start_osc_server, daemon=True)
    t.start()

if __name__ == "__main__":
    launch_osc_thread()  # start EEG listener thread
    app.run(host="127.0.0.1", port=5500, debug=True)
