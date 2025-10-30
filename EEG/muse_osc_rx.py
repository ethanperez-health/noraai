# muse_osc_rx.py
import time
import math
import requests
from pythonosc import dispatcher, osc_server

PC_SERVER = "http://127.0.0.1:5500"       # your Flask app base
POST_URL  = f"{PC_SERVER}/sensor"         # Flask sensor endpoint
OSC_PORT  = 5001                          # must match Mind Monitor

SEND_EVERY = 0.7                          # seconds between posts
last_sent  = 0.0
cache      = {"alpha":0,"beta":0,"theta":0,"gamma":0,"delta":0}

def post_state(state: str):
    try:
        requests.post(POST_URL, json={"eeg_state": state}, timeout=1.0)
    except Exception:
        pass

def derive_state(bands: dict) -> str:
    # simple, interpretable heuristics
    alpha = bands["alpha"]; beta = bands["beta"]; theta = bands["theta"]; gamma = bands["gamma"]; delta = bands["delta"]
    total = max(alpha + beta + theta + gamma + delta, 1e-6)

    a = alpha/total; b = beta/total; t = theta/total; g = gamma/total; d = delta/total

    # pick one dominant “mode”
    if b > 0.35 and b > a:         # strong beta
        return "high_beta (focused/alert)"
    if a > 0.35 and a > b:         # strong alpha
        return "alpha_relaxed"
    if t > 0.30:                    # theta heavy
        return "theta_drowsy"
    if g > 0.25:                    # gamma pronounced
        return "gamma_engaged"
    if d > 0.30:                    # delta spill
        return "delta_sleepy"
    return "balanced"

def _avg(vals):
    # ignore NaN, None
    clean = [v for v in vals if v is not None and not math.isnan(v)]
    return sum(clean)/len(clean) if clean else 0.0

def on_alpha(addr, *vals): cache["alpha"] = _avg(vals)
def on_beta(addr, *vals):  cache["beta"]  = _avg(vals)
def on_theta(addr, *vals): cache["theta"] = _avg(vals)
def on_gamma(addr, *vals): cache["gamma"] = _avg(vals)
def on_delta(addr, *vals): cache["delta"] = _avg(vals)

def tick(addr, *vals):
    # Mind Monitor fires /muse/eeg at ~10Hz; throttle our posts
    global last_sent
    now = time.time()
    if now - last_sent >= SEND_EVERY:
        last_sent = now
        state = derive_state(cache)
        post_state(state)

if __name__ == "__main__":
    disp = dispatcher.Dispatcher()
    # Mind Monitor paths (relative power)
    disp.map("/muse/elements/alpha_relative", on_alpha)
    disp.map("/muse/elements/beta_relative",  on_beta)
    disp.map("/muse/elements/theta_relative", on_theta)
    disp.map("/muse/elements/gamma_relative", on_gamma)
    disp.map("/muse/elements/delta_relative", on_delta)
    # Use raw tick to drive the throttle
    disp.map("/muse/eeg", tick)

    print(f"[EEG] Listening for OSC on 0.0.0.0:{OSC_PORT} (from Mind Monitor)…")
    server = osc_server.ThreadingOSCUDPServer(("0.0.0.0"_
