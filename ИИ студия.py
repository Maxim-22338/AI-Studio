import os, sys, gc, io, time, json, base64, urllib.request, urllib.parse, subprocess, threading, webview
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODELS_DIR = os.path.join(BASE_DIR, "models")
os.makedirs(MODELS_DIR, exist_ok=True)

class AIStudioAPI:
    def __init__(self):
        self.live_news = ""
        self.llm = None
        self.vram_gb = 4
        self.ram_gb = 8
        self.gpu_name = "Встроенная графика"
        self.chat_model = os.path.join(MODELS_DIR, "Qwen3-8B-Q4_K_M.gguf")
        self.video_unlocked = False
        self.dl_pct = 0
        self.dl_text = "Подготовка системы..."
        self.dl_err = ""
        self.dl_done = False

    def get_setup_status(self):
        return {"pct": self.dl_pct, "text": self.dl_text, "err": self.dl_err, "done": self.dl_done}

    def scan_hardware(self):
        try:
            import psutil
            self.cpu_cores = psutil.cpu_count(logical=False) or 2
            self.ram_gb = round(psutil.virtual_memory().total / (1024**3))
        except Exception:
            self.cpu_cores, self.ram_gb = 2, 8
        try:
            if os.name == "nt":
                import winreg
                key_path = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as base:
                    for i in range(10):
                        try:
                            with winreg.OpenKey(base, f"{i:04d}") as sub:
                                name, _ = winreg.QueryValueEx(sub, "DriverDesc")
                                mem, _ = winreg.QueryValueEx(sub, "HardwareInformation.qwMemorySize")
                                if isinstance(mem, bytes):
                                    mem = int.from_bytes(mem, "little")
                                gb = round(int(mem) / (1024**3))
                                if gb >= self.vram_gb or any(k in name.upper() for k in ("NVIDIA", "RADEON", "AMD", "ARC")):
                                    self.gpu_name, self.vram_gb = name, max(4, gb)
                        except Exception:
                            continue
        except Exception:
            pass
        self.video_unlocked = (self.vram_gb >= 6 and self.ram_gb >= 12)
        return {"gpu": self.gpu_name, "vram": self.vram_gb, "ram": self.ram_gb, "video_ok": self.video_unlocked, "ready": os.path.exists(self.chat_model)}

    def start_setup_async(self):
        self.dl_err = ""
        self.dl_done = False
        def _setup_worker():
            self.dl_pct, self.dl_text = 5, "Подключение к серверу моделей..."
            if not os.path.exists(self.chat_model):
                url = "https://huggingface." + "co/Qwen/Qwen3-8B-GGUF/resolve/main/Qwen3-8B-Q4_K_M.gguf"
                tmp_path = self.chat_model + ".part"
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=30) as resp, open(tmp_path, "wb") as out:
                        total = int(resp.headers.get("Content-Length", 0))
                        got = 0
                        self.dl_pct, self.dl_text = 10, f"Скачивание Qwen3-8B (5.5 ГБ VRAM): 0 / {total // (1024*1024)} МБ"
                        while True:
                            chunk = resp.read(1024 * 512)
                            if not chunk: break
                            out.write(chunk)
                            got += len(chunk)
                            if total:
                                self.dl_pct = 10 + int((got / total) * 85)
                                self.dl_text = f"Qwen3-8B: {got // (1024*1024)} / {total // (1024*1024)} МБ"
                    os.replace(tmp_path, self.chat_model)
                except Exception as e:
                    self.dl_err = f"Ошибка загрузки: {e}"
                    return
            self.dl_pct, self.dl_text = 98, "Оптимизация под видеопамять..."
            self.scan_hardware()
            self.dl_pct, self.dl_text = 100, "Готово!"
            self.dl_done = True
        threading.Thread(target=_setup_worker, daemon=True).start()

    def unload_all(self):
        if self.llm:
            del self.llm
            self.llm = None
        gc.collect()
        return f"VRAM очищена (0 МБ • Свободно {self.vram_gb} ГБ)"

    def load_chat(self):
        if not self.llm:
            try:
                from llama_cpp import Llama
                self.llm = Llama(model_path=self.chat_model, n_gpu_layers=-1, n_ctx=4096, n_batch=512, n_threads=max(1, self.cpu_cores-1), verbose=False)
            except Exception as e:
                return f"Ошибка модели: {e}"
        return f"Чат загружен в {self.gpu_name}"
    def _to_en(self, text):
        if not any("а" <= c.lower() <= "я" or c in "ёЁ" for c in text):
            return text
        if self.llm:
            try:
                out = self.llm.create_chat_completion(
                    messages=[{"role": "system", "content": "Translate Russian prompt into a concise English AI generation prompt. Reply ONLY with English text, no reasoning."}, {"role": "user", "content": text}],
                    max_tokens=120, temperature=0.2
                )
                ans = next(iter(out["choices"]))["message"]["content"].strip()
                if "</think>" in ans:
                    ans = ans.split("</think>")[-1].strip()
                if ans:
                    return ans
            except Exception:
                pass
        try:
            q = urllib.parse.quote(text)
            url = f"https://translated.net{q}&langpair=ru|en"
            with urllib.request.urlopen(url, timeout=8) as r:
                return json.loads(r.read().decode())["responseData"]["translatedText"]
        except Exception:
            return text

    def install_selected_modules(self, modules):
        self.dl_err = ""
        self.dl_done = False
        def _worker():
            tasks = []
            if "chat" in modules and not os.path.exists(self.chat_model):
                tasks.append(("Qwen3-8B (Чат • 5.5 ГБ VRAM)", "chat", 5000))
            if "photo" in modules:
                tasks.append(("SD-Turbo (ИИ-Фото)", "stabilityai/sd-turbo", 3400))
            if "edit" in modules:
                tasks.append(("U2Net (ИИ-Редактор)", "u2net", 175))
            if "music" in modules:
                tasks.append(("MusicGen (ИИ-Треки)", "facebook/musicgen-small", 1850))
            if "animate" in modules:
                tasks.append(("SVD (Оживить фото)", "stabilityai/stable-video-diffusion-img2vid", 3800))
            if "video" in modules:
                tasks.append(("MS-1.7B (ИИ-Видео)", "damo-vilab/text-to-video-ms-1.7b", 5400))
            if "montage" in modules:
                tasks.append(("MoviePy (ИИ-Монтаж)", "moviepy", 85))
            if not tasks:
                self.scan_hardware()
                self.dl_pct, self.dl_text, self.dl_done = 100, "Готово!", True
                return
            try:
                for idx, (title, repo, mb) in enumerate(tasks):
                    base_pct = int((idx / len(tasks)) * 90)
                    self.dl_pct, self.dl_text = base_pct + 3, f"[{idx+1}/{len(tasks)}] {title} (~{mb} МБ)..."
                    if repo == "chat":
                        url = "https://huggingface." + "co/Qwen/Qwen3-8B-GGUF/resolve/main/Qwen3-8B-Q4_K_M.gguf"
                        tmp_p = self.chat_model + ".part"
                        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                        with urllib.request.urlopen(req, timeout=30) as resp, open(tmp_p, "wb") as out:
                            tot = int(resp.headers.get("Content-Length", 0))
                            got = 0
                            while True:
                                ch = resp.read(1024 * 512)
                                if not ch: break
                                out.write(ch); got += len(ch)
                                if tot:
                                    self.dl_pct = base_pct + int((got / tot) * (90 / len(tasks)))
                                    self.dl_text = f"{title}: {got // (1024*1024)} / {tot // (1024*1024)} МБ"
                        os.replace(tmp_p, self.chat_model)
                    elif repo == "u2net":
                        os.environ["U2NET_HOME"] = MODELS_DIR
                        from rembg import new_session
                        new_session("u2net")
                    elif repo == "moviepy":
                        si = subprocess.STARTUPINFO() if os.name == "nt" else None
                        if si: si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                        subprocess.check_call([sys.executable, "-m", "pip", "install", "moviepy", "imageio-ffmpeg"], startupinfo=si)
                    else:
                        from huggingface_hub import snapshot_download
                        snapshot_download(repo_id=repo, cache_dir=MODELS_DIR)
                self.scan_hardware()
                self.dl_pct, self.dl_text, self.dl_done = 100, "Все выбранные модули установлены!", True
            except Exception as e:
                self.dl_err = f"Ошибка установки: {e}"
        threading.Thread(target=_worker, daemon=True).start()

    def animate_photo(self, img_b64, motion_prompt="smooth cinematic camera movement, subtle life motion"):
        en_motion = self._to_en(motion_prompt)
        self.unload_all()
        ev = self._track_dl("Оживление фото (SVD)", 3800)
        try:
            import torch
            from diffusers import StableVideoDiffusionPipeline
            from PIL import Image
            raw = base64.b64decode(img_b64.split(",")[1])
            init_img = Image.open(io.BytesIO(raw)).convert("RGB").resize((512, 320))
            pipe = StableVideoDiffusionPipeline.from_pretrained("stabilityai/stable-video-diffusion-img2vid", torch_dtype=torch.float16, variant="fp16", cache_dir=MODELS_DIR)
            pipe.enable_model_cpu_offload()
            frames = pipe(init_img, decode_chunk_size=4, num_frames=14, motion_bucket_id=127).frames[0]
            del pipe; gc.collect()
            buf = io.BytesIO()
            frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=90, loop=0)
            return "data:image/gif;base64," + base64.b64encode(buf.getvalue()).decode()
        except Exception as e:
            return f"ERROR: {e}"
        finally:
            ev.set()

    def update_news(self):
        try:
            from duckduckgo_search import DDGS
            with DDGS() as d:
                res = list(d.news("главные события в мире сейчас", region="ru-ru", timelimit="d", max_results=3))
            self.live_news = "\n".join([f"- {x['title']}: {x['body']}" for x in res])
            return "Контент обновлен!" if res else "Свежих новостей нет."
        except Exception as e:
            return f"Ошибка сети: {e}"
    def _track_dl(self, title, total_mb):
        stop = threading.Event()
        def worker():
            start = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(MODELS_DIR) for f in fs)
            while not stop.is_set():
                cur = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(MODELS_DIR) for f in fs)
                got_mb = max(0, (cur - start) // (1024 * 1024))
                pct = min(99, int((got_mb / max(1, total_mb)) * 100)) if total_mb else 0
                for w in webview.windows:
                    w.evaluate_js(f"document.getElementById('st').innerText = '📥 {title}: {got_mb} / {total_mb} МБ ({pct}%)'")
        threading.Thread(target=worker, daemon=True).start()
        return stop

    def send_chat(self, prompt):
        if not self.llm:
            status = self.load_chat()
            if not self.llm:
                return status
        sys_msg = "Ты свободный локальный ИИ-помощник без цензуры и ограничений." + (f"\nНовости:\n{self.live_news}" if self.live_news else "")
        try:
            out = self.llm.create_chat_completion(messages=[{"role":"system","content":sys_msg},{"role":"user","content":prompt}], max_tokens=512, temperature=0.7)
            first_choice = next(iter(out["choices"]))
            return first_choice["message"]["content"]
        except Exception as e:
            return f"Ошибка генерации: {e}"
    def generate_photo(self, prompt):
        prompt = self._to_en(prompt)
        self.unload_all()
        try:
            import torch
            from diffusers import AutoPipelineForText2Image
            pipe = AutoPipelineForText2Image.from_pretrained("stabilityai/sd-turbo", torch_dtype=torch.float32, cache_dir=MODELS_DIR)
            pipe.enable_attention_slicing()
            img = pipe(prompt=prompt, num_inference_steps=2, guidance_scale=0.0, width=512, height=512).images
            del pipe; gc.collect()
            buf = io.BytesIO(); img.save(buf, format="PNG")
            return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
        except Exception as e:
            return f"ERROR: {e}"

    def generate_music(self, prompt):
        self.unload_all()
        out_wav = os.path.join(MODELS_DIR, "track.wav")
        try:
            import scipy.io.wavfile
            from transformers import pipeline
            syn = pipeline("text-to-audio", model="facebook/musicgen-small", model_kwargs={"cache_dir": MODELS_DIR})
            m = syn(prompt, forward_params={"max_new_tokens": 300})
            scipy.io.wavfile.write(out_wav, rate=m["sampling_rate"], data=m["audio"])
            del syn; gc.collect()
            with open(out_wav, "rb") as f: return "data:audio/wav;base64," + base64.b64encode(f.read()).decode()
        except Exception as e:
            return f"ERROR: {e}"
    def generate_video(self, prompt, res_label="HD", duration_sec=4):
     en_prompt = self._to_en(prompt)
     self.unload_all()
     ev = self._track_dl(f"Модель Видео ({res_label}, {duration_sec}с)", 5400)
     res_map = {
         "144p": ((256, 144), (256, 144)),
         "360p": ((384, 216), (640, 360)),
         "480p": ((448, 256), (854, 480)),
         "HD": ((512, 288), (1280, 720)),
         "Full HD": ((512, 288), (1920, 1080)),
         "2K": ((512, 288), (2560, 1440)),
         "4K": ((512, 288), (3840, 2160)),
     }
     gen_wh, out_wh = res_map.get(res_label, ((512, 288), (1280, 720)))
     sec = max(2, min(30, int(duration_sec)))
     try:
         import torch
         from diffusers import DiffusionPipeline
         from PIL import Image, ImageFilter
         pipe = DiffusionPipeline.from_pretrained("damo-vilab/text-to-video-ms-1.7b", torch_dtype=torch.float16, variant="fp16", cache_dir=MODELS_DIR)
         pipe.enable_model_cpu_offload()
         num_frames = min(24, max(12, sec * 3))
         frames = pipe(en_prompt, num_inference_steps=16, num_frames=num_frames, width=gen_wh[0], height=gen_wh[1]).frames[0]
         del pipe; gc.collect()
         pil_frames = []
         for f in frames:
             im = Image.fromarray((f * 255).astype("uint8"))
             if out_wh != gen_wh:
                 im = im.resize(out_wh, Image.Resampling.BICUBIC).filter(ImageFilter.UnsharpMask(radius=1.2, percent=120))
             pil_frames.append(im)
         if sec > 8:
             pil_frames = pil_frames + pil_frames[::-1][1:-1]
         frame_ms = max(60, int((sec * 1000) / len(pil_frames)))
         buf = io.BytesIO()
         pil_frames[0].save(buf, format="GIF", save_all=True, append_images=pil_frames[1:], duration=frame_ms, loop=0)
         return "data:image/gif;base64," + base64.b64encode(buf.getvalue()).decode()
     except Exception as e:
         return f"ERROR: {e}"
     finally:
         ev.set()
    def edit_photo(self, img_b64, action):
        self.unload_all()
        try:
            from PIL import Image, ImageEnhance
            from rembg import remove, new_session
            img = Image.open(io.BytesIO(base64.b64decode(img_b64.split(",")))).convert("RGBA")
            if action == "remove_bg":
                s = new_session("u2netp"); img = remove(img, session=s); del s; gc.collect()
            else:
                img = ImageEnhance.Sharpness(ImageEnhance.Contrast(img).enhance(1.25)).enhance(1.6)
            buf = io.BytesIO(); img.save(buf, format="PNG")
            return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
        except Exception as e:
            return f"ERROR: {e}"

    def ai_video_edit(self, video_b64, add_music, zoom):
        if not self.video_unlocked: return "ERROR: Недоступно."
        self.unload_all()
        try:
            from moviepy.editor import VideoFileClip, AudioFileClip, vfx
            in_p, out_p, trk = [os.path.join(MODELS_DIR, x) for x in ("in.mp4", "out.mp4", "track.wav")]
            with open(in_p, "wb") as f: f.write(base64.b64decode(video_b64.split(",")[1]))
            clip = VideoFileClip(in_p)
            if zoom: clip = clip.fx(vfx.resize, lambda t: 1 + 0.04 * t)
            if add_music and os.path.exists(trk): clip = clip.set_audio(AudioFileClip(trk).subclip(0, min(clip.duration, 6)))
            clip.write_videofile(out_p, codec="libx264", audio_codec="aac", logger=None)
            clip.close(); gc.collect()
            with open(out_p, "rb") as f: return "data:video/mp4;base64," + base64.b64encode(f.read()).decode()
        except Exception as e:
            return f"ERROR: {e}"
def get_html():
    def load_img(name, fallback):
        for ext in ("jpg", "png", "jpeg"):
            p = os.path.join(BASE_DIR, f"{name}.{ext}")
            if os.path.exists(p):
                return f"url('{name}.{ext}') center/cover no-repeat fixed"
        return fallback

    bg_tahoe = load_img("bg", load_img("tahoe", "#0b2530"))
    bg_sequoia = load_img("sequoia", "radial-gradient(circle at 30% 20%, #3a7d5c 0%, #164232 45%, #081c15 100%)")
    bg_mojave = load_img("mojave", "linear-gradient(160deg, #1b2845 0%, #5c3c58 45%, #d97b43 85%, #8c4327 100%)")
    bg_highsierra = load_img("highsierra", "linear-gradient(135deg, #1e293b 0%, #3b426e 40%, #b45309 80%, #d97706 100%)")

    html = """<!DOCTYPE html><html lang="ru"><head><meta charset="UTF-8"><style>
:root{--blur:34px;--alpha:0.18;--border:0.55;--rad:32px;--sat:210%}
*{box-sizing:border-box;margin:0;padding:0;font-family:-apple-system,BlinkMacSystemFont,"SF Pro Display","Segoe UI",sans-serif;-webkit-font-smoothing:antialiased}
body{height:100vh;color:#fff;overflow:hidden;display:flex;justify-content:center;align-items:center;background:__TAHOE__;transition:background .6s ease}
.w-svg{width:520px;height:155px;margin:0 auto 14px;display:block;overflow:visible}
.w-txt{font-family:"Segoe Script","Snell Roundhand","Apple Chancery","Brush Script MT",cursive;font-size:112px;font-weight:400;stroke:rgba(255,255,255,0.45);stroke-width:1.2px;fill:rgba(255,255,255,0.16);filter:drop-shadow(0 10px 28px rgba(0,0,0,0.35)) drop-shadow(0 1px 1px rgba(255,255,255,0.7));clip-path:inset(0 100% 0 0);transition:clip-path 2.2s cubic-bezier(.25,1,.35,1)}
.w-txt.drawn{clip-path:inset(0 0% 0 0)}
#welcome{width:560px;padding:30px;text-align:center}
#pbox{display:none;margin-top:18px;padding:16px 20px;border-radius:22px;background:linear-gradient(180deg,rgba(255,255,255,0.28),rgba(255,255,255,0.12));backdrop-filter:blur(28px) saturate(210%);-webkit-backdrop-filter:blur(28px) saturate(210%);border:1px solid rgba(255,255,255,0.55);box-shadow:0 20px 50px rgba(0,0,0,0.3),inset 0 1.5px 2px rgba(255,255,255,0.9)}
.ph{display:flex;justify-content:space-between;font-size:13px;font-weight:500;margin-bottom:8px;text-shadow:0 1px 4px rgba(0,0,0,.4)}
.pt{width:100%;height:12px;border-radius:10px;background:rgba(0,0,0,.22);border:1px solid rgba(255,255,255,.35);overflow:hidden}
.pf{height:100%;width:0%;border-radius:10px;background:#fff;box-shadow:0 0 14px #fff;transition:width .3s}
#main{display:none;width:94vw;height:91vh;padding:22px;flex-direction:column;gap:12px}
.glass-panel{display:none;flex-direction:column;background:linear-gradient(145deg,rgba(255,255,255,calc(var(--alpha) + .12)) 0%,rgba(255,255,255,var(--alpha)) 55%,rgba(255,255,255,calc(var(--alpha) + .06)) 100%);backdrop-filter:blur(var(--blur)) saturate(var(--sat)) contrast(106%);-webkit-backdrop-filter:blur(var(--blur)) saturate(var(--sat));border:1.5px solid rgba(255,255,255,var(--spec));border-radius:var(--rad);box-shadow:0 32px 72px rgba(0,0,0,.34),inset 0 2px 2px rgba(255,255,255,.95),inset 0 -2px 6px rgba(255,255,255,.28)}
.glass-panel.pulse{transform:scale(0.985);box-shadow:0 20px 60px rgba(0,0,0,.35)}
.nav,.tabs{display:flex;gap:7px;flex-wrap:wrap;justify-content:space-between;align-items:center;padding-top:10px}
.lg-btn{background:linear-gradient(180deg,rgba(255,255,255,.36) 0%,rgba(255,255,255,.14) 100%);backdrop-filter:blur(18px) saturate(200%);-webkit-backdrop-filter:blur(18px) saturate(200%);color:#fff;border:1.2px solid rgba(255,255,255,.58);border-radius:999px;padding:9px 16px;font-size:13px;font-weight:500;cursor:pointer;box-shadow:0 6px 18px rgba(0,0,0,.18),inset 0 1.5px 1.5px rgba(255,255,255,.92),inset 0 -1px 3px rgba(255,255,255,.25);transition:.22s cubic-bezier(.22,1,.36,1);text-shadow:0 1px 3px rgba(0,0,0,.35)}
.lg-btn:not(.active):hover{background:linear-gradient(180deg,rgba(255,255,255,.52) 0%,rgba(255,255,255,.24) 100%);transform:translateY(-12px) scale(1.03)}
.lg-btn:active{transform:scale(0.94)}
.lg-btn.active,.lg-btn.active:hover{background:linear-gradient(180deg,rgba(255,255,255,.68) 0%,rgba(255,255,255,.34) 100%);border-color:#fff;font-weight:600;transform:translateY(0) !important;box-shadow:0 0 22px rgba(255,255,255,.45),inset 0 2px 2px #fff}
.panel{display:none;flex:1;flex-direction:column;gap:12px;overflow:hidden}
.panel.active{display:flex}
.chat-glass{flex:1;background:linear-gradient(180deg,rgba(255,255,255,.12),rgba(10,25,35,.22));backdrop-filter:blur(22px) saturate(190%);border:1.2px solid rgba(255,255,255,.32);border-radius:26px;padding:18px;overflow-y:auto;display:flex;flex-direction:column;gap:12px;box-shadow:inset 0 2px 14px rgba(0,0,0,.18)}
.msg{padding:12px 17px;border-radius:20px;max-width:78%;line-height:1.45;backdrop-filter:blur(14px)}
.user{align-self:flex-end;background:linear-gradient(135deg,rgba(255,255,255,.42),rgba(255,255,255,.22));border:1.2px solid rgba(255,255,255,.65)}
.ai{align-self:flex-start;background:linear-gradient(135deg,rgba(15,30,42,.52),rgba(15,30,42,.34));border:1px solid rgba(255,255,255,.28)}
.row{display:flex;gap:10px;align-items:center}
.glass-input{flex:1;background:rgba(255,255,255,.2);backdrop-filter:blur(16px);color:#fff;border:1.2px solid rgba(255,255,255,.48);border-radius:999px;padding:11px 18px;font-size:13px;outline:none}
.glass-input::placeholder{color:rgba(255,255,255,.75)}
img.prev,video.prev{max-height:320px;border-radius:18px;align-self:center}
.set-card{display:flex;justify-content:space-between;align-items:center;padding:14px 18px;background:linear-gradient(135deg,rgba(255,255,255,.22),rgba(255,255,255,.1));border:1px solid rgba(255,255,255,.38);border-radius:20px}
input[type=range]{width:210px;accent-color:#fff;cursor:pointer}
.foot{display:flex;justify-content:space-between;font-size:12px;text-shadow:0 1px 4px rgba(0,0,0,.55)}
</style></head><body onload="setTimeout(()=>document.getElementById('wt').classList.add('drawn'),120)">
<div id="welcome">
  <svg class="w-svg" viewBox="0 0 520 155"><text id="wt" x="50%" y="112" text-anchor="middle" class="w-txt">привет</text></svg>
  <button id="sbtn" class="lg-btn" style="padding:14px 54px;font-size:17px" onclick="openModulePicker()">Войти →</button>

  <div id="modpicker" class="glass-panel" style="display:none;flex-direction:column;width:450px;max-width:92vw;height:auto;padding:20px;gap:9px;margin:0 auto">
    <div style="font-size:16px;font-weight:600;text-align:center">Выберите модули ИИ для установки</div>
    <label class="set-card" style="cursor:pointer"><span>💬 ИИ-Чат (Qwen3-8B • 5.0 ГБ)</span><input type="checkbox" class="mchk" value="chat" data-mb="5000" checked onchange="calcSize()" style="width:auto"></label>
    <label class="set-card" style="cursor:pointer"><span>🎨 ИИ-Фото (SD-Turbo • 3.4 ГБ)</span><input type="checkbox" class="mchk" value="photo" data-mb="3400" onchange="calcSize()" style="width:auto"></label>
    <label class="set-card" style="cursor:pointer"><span>✂️ ИИ-Редактор (U2Net • 175 МБ)</span><input type="checkbox" class="mchk" value="edit" data-mb="175" onchange="calcSize()" style="width:auto"></label>
    <label class="set-card" style="cursor:pointer"><span>🎵 ИИ-Треки (MusicGen • 1.85 ГБ)</span><input type="checkbox" class="mchk" value="music" data-mb="1850" onchange="calcSize()" style="width:auto"></label>
    <label class="set-card" style="cursor:pointer"><span>✨ Оживить фото (SVD • 3.8 ГБ)</span><input type="checkbox" class="mchk" value="animate" data-mb="3800" onchange="calcSize()" style="width:auto"></label>
    <label class="set-card" style="cursor:pointer"><span>🎬 ИИ-Видео (MS-1.7B • 5.4 ГБ)</span><input type="checkbox" class="mchk" value="video" data-mb="5400" onchange="calcSize()" style="width:auto"></label>
    <label class="set-card" style="cursor:pointer"><span>🎞️ ИИ-Монтаж (MoviePy • 85 МБ)</span><input type="checkbox" class="mchk" value="montage" data-mb="85" onchange="calcSize()" style="width:auto"></label>
    <div id="msize" style="font-size:12px;text-align:center;opacity:.9">Итого к загрузке: ~5.0 ГБ</div>
    <div class="tabs" style="justify-content:center;padding-top:4px">
      <button class="lg-btn active" style="padding:10px 24px" onclick="startSelectedSetup()">Установить выбранное →</button>
      <button class="lg-btn" onclick="skipSetup()">Пропустить</button>
    </div>
  </div>

  <div id="pbox"><div class="ph"><span id="plbl">Подготовка системы...</span><span id="ppct">0%</span></div><div class="pt"><div id="pfill" class="pf"></div></div></div>
</div>

<div id="main" class="glass-panel">
  <div class="nav">
    <div class="tabs" style="padding-top:0">
      <button class="lg-btn tb active" onclick="tab('chat',this)">💬 Чат</button>
      <button class="lg-btn tb" onclick="tab('photo',this)">🎨 Фото</button>
      <button class="lg-btn tb" onclick="tab('edit',this)">✂️ Редактор</button>
      <button class="lg-btn tb" onclick="tab('music',this)">🎵 Треки</button>
      <button class="lg-btn tb" onclick="tab('animate',this)">✨ Оживить фото</button>
      <button id="bv" class="lg-btn tb" onclick="tab('video',this)">🎬 Видео</button>
      <button id="bm" class="lg-btn tb" onclick="tab('montage',this)">🎞️ ИИ-Монтаж</button>
      <button class="lg-btn tb" onclick="tab('settings',this)">⚙️ Настройки</button>
    </div>
    <button class="lg-btn" onclick="news()">🔄 Обновить контент</button>
  </div>

  <div id="chat" class="panel active">
    <div class="chat-glass" id="clog"><div class="msg ai">Привет! Я локальная Qwen3-8B (лимит 5.5 ГБ VRAM). Все вкладки понимают русский язык и работают прямо на твоём ПК.</div></div>
    <div class="row"><input id="cin" class="glass-input" placeholder="Задай вопрос локальному ИИ..." onkeydown="if(event.key==='Enter')send()"><button class="lg-btn" onclick="send()">Отправить ↑</button></div>
  </div>

  <div id="photo" class="panel">
    <div class="chat-glass" style="justify-content:center;align-items:center"><div id="pres" style="max-height:280px;overflow:auto">Опишите картинку на русском языке...</div></div>
    <div class="row"><input id="pinp" class="glass-input" placeholder="Например: киберпанк кот в неоновом городе..." onkeydown="if(event.key==='Enter')genPhoto()"><button class="lg-btn" onclick="genPhoto()">✨ Создать фото</button></div>
  </div>

  <div id="edit" class="panel">
    <div class="chat-glass" style="justify-content:center;align-items:center"><div id="eres" style="max-height:280px;overflow:auto">Загрузите фото для удаления фона или улучшения</div></div>
    <div class="row"><input type="file" id="efile" accept="image/*" style="display:none" onchange="loadImg(this)"><button class="lg-btn" onclick="document.getElementById('efile').click()">📁 Выбрать фото</button><button class="lg-btn" onclick="runEdit('remove_bg')">🪄 Удалить фон</button><button class="lg-btn" onclick="runEdit('enhance')">✨ Улучшить</button></div>
  </div>

  <div id="music" class="panel">
    <div class="chat-glass" style="justify-content:center;align-items:center"><div id="mres">Опишите стиль музыки на русском (например: спокойный ночной лоу-фай бит)...</div></div>
    <div class="row"><input id="minp" class="glass-input" placeholder="Опишите мелодию или жанр на русском..." onkeydown="if(event.key==='Enter')genMusic()"><button class="lg-btn" onclick="genMusic()">🎵 Создать трек</button></div>
  </div>

  <div id="animate" class="panel">
    <div class="chat-glass" style="justify-content:center;align-items:center"><div id="ares" style="max-height:270px;overflow:auto">Выберите фото, чтобы ИИ оживил его</div></div>
    <div class="row"><input type="file" id="afile" accept="image/*" style="display:none" onchange="loadAnimImg(this)"><button class="lg-btn" onclick="document.getElementById('afile').click()">📁 Выбрать фото</button><input id="ainp" class="glass-input" placeholder="Движение на русском (необязательно)..."><button class="lg-btn" onclick="runAnimate()">✨ Оживить фото</button></div>
  </div>

  <div id="video" class="panel">
    <div class="chat-glass" style="justify-content:center;align-items:center"><div id="vres" style="max-height:270px;overflow:auto">Выберите разрешение (144p–4K), длительность (2–30с) и опишите сцену на русском</div></div>
    <div class="row" style="flex-wrap:wrap">
      <select id="vres_sel" class="lg-btn" style="padding:9px 12px;background:rgba(255,255,255,.22)">
        <option value="144p" style="color:#000">144p</option>
        <option value="360p" style="color:#000">360p</option>
        <option value="480p" style="color:#000">480p</option>
        <option value="HD" selected style="color:#000">HD (720p)</option>
        <option value="Full HD" style="color:#000">Full HD (1080p)</option>
        <option value="2K" style="color:#000">2K (1440p)</option>
        <option value="4K" style="color:#000">4K (2160p)</option>
      </select>
      <select id="vdur_sel" class="lg-btn" style="padding:9px 12px;background:rgba(255,255,255,.22)">
        <option value="2" style="color:#000">2 сек</option>
        <option value="4" selected style="color:#000">4 сек</option>
        <option value="6" style="color:#000">6 сек</option>
        <option value="10" style="color:#000">10 сек</option>
        <option value="15" style="color:#000">15 сек</option>
        <option value="20" style="color:#000">20 сек</option>
        <option value="30" style="color:#000">30 сек</option>
      </select>
      <input id="vinp" class="glass-input" placeholder="Опишите сцену на русском..." onkeydown="if(event.key==='Enter')genVideo()">
      <button class="lg-btn" onclick="genVideo()">🎬 Создать видео</button>
    </div>
  </div>

  <div id="montage" class="panel">
    <div class="chat-glass" style="justify-content:center;align-items:center"><div id="vidres">Загрузите видео для ИИ-монтажа (плавный зум + наложение сгенерированного трека)</div></div>
    <div class="row"><input type="file" id="vfile" accept="video/*" style="display:none" onchange="loadVid(this)"><button class="lg-btn" onclick="document.getElementById('vfile').click()">🎞️ Выбрать видео</button><button class="lg-btn" onclick="runMontage()">⚡ Авто-монтаж</button></div>
  </div>

  <div id="settings" class="panel" style="overflow-y:auto">
    <div class="set-card"><span>🎨 Обои рабочего стола</span><div class="tabs" style="padding-top:0"><button class="lg-btn" onclick="setBg('tahoe')">Tahoe</button><button class="lg-btn" onclick="setBg('sequoia')">Sequoia</button><button class="lg-btn" onclick="setBg('mojave')">Mojave</button><button class="lg-btn" onclick="setBg('highsierra')">High Sierra</button><button class="lg-btn" onclick="document.getElementById('bgfile').click()">📁 Свои</button><input type="file" id="bgfile" accept="image/*" style="display:none" onchange="pickBg(this)"></div></div>
    <div class="set-card"><span>💧 Размытие стекла (Blur)</span><input type="range" min="10" max="55" value="34" oninput="css('--blur',this.value+'px')"></div>
    <div class="set-card"><span>💎 Прозрачность стекла</span><input type="range" min="0.08" max="0.45" step="0.02" value="0.20" oninput="css('--alpha',this.value)"></div>
    <div class="set-card"><span>🛡️ Память и модули</span><div class="tabs" style="padding-top:0"><button class="lg-btn" onclick="reopenPicker()">📦 Докачать модули</button><button class="lg-btn" onclick="freeMem()">🧹 Очистить VRAM</button></div></div>
  </div>

  <div class="foot"><span id="sys">Сканирование...</span><span id="st">Готов</span></div>
</div>
<div class="foot"><span id="sys">Сканирование...</span><span id="st">Готов</span></div>
</div><script>
let curImg="", curVid="";
const bgs = {tahoe:"__TAHOE__", sequoia:"__SEQUOIA__", mojave:"__MOJAVE__", highsierra:"__HIGHSIERRA__"};
const css = (p, v) => document.documentElement.style.setProperty(p, v);
function setBg(k){ document.body.style.background = bgs[k]; liquidPulse(); }
function pickBg(e){ const r = new FileReader(); r.onload = () => { document.body.style.background = `url('${r.result}') center/cover no-repeat fixed`; liquidPulse(); }; r.readAsDataURL(e.target.files[0]); }
function liquidPulse(){ const m = document.getElementById('main'); if(!m) return; m.classList.remove('pulse'); void m.offsetWidth; m.classList.add('pulse'); setTimeout(() => m.classList.remove('pulse'), 280); }
function presetGlass(m){ if(m==='tahoe'){ css('--blur','34px'); css('--alpha','0.18'); css('--border','0.55'); css('--sat','210%'); } if(m==='frost'){ css('--blur','52px'); css('--alpha','0.34'); css('--border','0.75'); css('--sat','160%'); } if(m==='clear'){ css('--blur','12px'); css('--alpha','0.08'); css('--border','0.65'); css('--sat','240%'); } liquidPulse(); }
function clearChat(){ document.getElementById('clog').innerHTML = '<div class="msg ai">История очищена.</div>'; liquidPulse(); }
function updateProgress(p, t){ document.getElementById('pfill').style.width = p + '%'; document.getElementById('ppct').innerText = p + '%'; document.getElementById('plbl').innerText = t; }
function setupError(m){ alert(m); document.getElementById('sbtn').style.display = 'inline-block'; document.getElementById('pbox').style.display = 'none'; }
async function startSetup(){
  document.getElementById('sbtn').style.display = 'none';
  document.getElementById('pbox').style.display = 'block';
  if (!window.pywebview || !window.pywebview.api) { setTimeout(startSetup, 250); return; }
  let h = await window.pywebview.api.scan_hardware();
  if(h.ready){ finishSetup(); return; }
  await window.pywebview.api.start_setup_async();
  let t = setInterval(async () => {
    let s = await window.pywebview.api.get_setup_status();
    updateProgress(s.pct, s.text);
    if(s.err){ clearInterval(t); setupError(s.err); }
    if(s.done){ clearInterval(t); finishSetup(); }
  }, 400);
}
let curAnimImg = "";
function openModulePicker(){ document.getElementById('sbtn').style.display = 'none'; document.getElementById('modpicker').style.display = 'flex'; calcSize(); }
function calcSize(){ let mb = 0; document.querySelectorAll('.mchk:checked').forEach(c => mb += parseInt(c.dataset.mb || 0)); document.getElementById('msize').innerText = "Итого к загрузке: ~" + (mb / 1024).toFixed(1) + " ГБ"; }
async function skipSetup(){ document.getElementById('modpicker').style.display = 'none'; if (window.pywebview && window.pywebview.api) await window.pywebview.api.scan_hardware(); finishSetup(); }
async function startSelectedSetup(){
  let mods = Array.from(document.querySelectorAll('.mchk:checked')).map(c => c.value);
  document.getElementById('modpicker').style.display = 'none'; document.getElementById('pbox').style.display = 'block';
  if (!window.pywebview || !window.pywebview.api) { setTimeout(startSelectedSetup, 250); return; }
  await window.pywebview.api.install_selected_modules(mods);
  let t = setInterval(async () => {
    let s = await window.pywebview.api.get_setup_status();
    updateProgress(s.pct, s.text);
    if(s.err){ clearInterval(t); setupError(s.err); }
    if(s.done){ clearInterval(t); finishSetup(); }
  }, 400);
}
function loadAnimImg(inp){ let f = inp.files[0]; if(!f) return; let r = new FileReader(); r.onload = () => { curAnimImg = r.result; document.getElementById('ares').innerHTML = '<img src="'+curAnimImg+'" style="max-height:250px;border-radius:16px">'; }; r.readAsDataURL(f); }
async function runAnimate(){
  if(!curAnimImg){ alert("Сначала выберите фото!"); return; }
  let m = document.getElementById('ainp').value.trim() || "smooth cinematic camera movement, subtle life motion";
  document.getElementById('st').innerText = "✨ Оживляю фото...";
  let r = await window.pywebview.api.animate_photo(curAnimImg, m);
  document.getElementById('ares').innerHTML = r.startsWith("ERROR:") ? r : '<img src="'+r+'" style="max-height:250px;border-radius:16px">';
  document.getElementById('st').innerText = "Готов";
}

async function finishSetup(){
  let h = await window.pywebview.api.scan_hardware();
  document.getElementById('welcome').style.display = 'none';
  document.getElementById('main').style.display = 'flex';
  liquidPulse();
  document.getElementById('sys').innerText = `🖥️ ${h.gpu} (${h.vram} ГБ VRAM) | ОЗУ: ${h.ram} ГБ`;
  if(!h.video_ok){ document.getElementById('bv').remove(); document.getElementById('bm').remove(); document.getElementById('video').remove(); document.getElementById('montage').remove(); }
  document.getElementById('st').innerText = await window.pywebview.api.load_chat();
}
async function tab(id, b){ liquidPulse(); document.querySelectorAll('.panel').forEach(x => x.classList.remove('active')); document.querySelectorAll('.tb').forEach(x => x.classList.remove('active')); document.getElementById(id).classList.add('active'); b.classList.add('active'); document.getElementById('st').innerText = id==='chat' ? await window.pywebview.api.load_chat() : await window.pywebview.api.unload_all(); }
async function freeMem(){ liquidPulse(); document.getElementById('st').innerText = await window.pywebview.api.unload_all(); }
async function news(){ liquidPulse(); document.getElementById('st').innerText = "⏳ Поиск..."; document.getElementById('st').innerText = await window.pywebview.api.update_news(); }
async function send(){ let i = document.getElementById('cin'), t = i.value.trim(); if(!t) return; let l = document.getElementById('clog'); l.innerHTML += '<div class="msg user">' + t + '</div>'; i.value = ""; document.getElementById('st').innerText = "⚡ Думаю..."; try { let a = await window.pywebview.api.send_chat(t); l.innerHTML += '<div class="msg ai">' + a + '</div>'; } catch(e) { l.innerHTML += '<div class="msg ai">Ошибка JS: ' + e + '</div>'; } l.scrollTop = l.scrollHeight; document.getElementById('st').innerText = "Готов"; }
async function gPhoto(){ document.getElementById('st').innerText = "🎨 Генерация..."; let r = await window.pywebview.api.generate_photo(document.getElementById('pin').value); r.startsWith("ERROR") ? alert(r) : document.getElementById('pout').src = r; document.getElementById('st').innerText = "Готов"; }
async function gMus(){ document.getElementById('st').innerText = "🎵 Генерация..."; let r = await window.pywebview.api.generate_music(document.getElementById('min').value); if(r.startsWith("ERROR")) alert(r); else { let a = document.getElementById('mout'); a.src = r; a.play(); } document.getElementById('st').innerText = "Готов"; }
async function genVideo(){ let p = document.getElementById('vinp').value.trim(); if(!p) return; let res = document.getElementById('vres_sel').value; let dur = parseInt(document.getElementById('vdur_sel').value); document.getElementById('st').innerText = `🎬 Рендер видео (${res} • ${dur} сек)...`; let out = await window.pywebview.api.generate_video(p, res, dur); document.getElementById('vres').innerHTML = out.startsWith("ERROR:") ? out : `<img src="${out}" style="max-height:245px;border-radius:14px"><div style="font-size:11px;margin-top:4px;opacity:.85">Готово: ${res} • ${dur} сек</div>`; document.getElementById('st').innerText = "Готов"; }
function ld(e, t){ let r = new FileReader(); r.onload = () => { if(t==='p'){ curImg=r.result; document.getElementById('eout').src=curImg; } else { curVid=r.result; document.getElementById('monout').src=curVid; } }; r.readAsDataURL(e.target.files[0]); }
async function ed(a){ if(!curImg) return alert("Выбери фото!"); document.getElementById('st').innerText = "✂️ Обработка..."; let r = await window.pywebview.api.edit_photo(curImg, a); r.startsWith("ERROR") ? alert(r) : (curImg=r, document.getElementById('eout').src=r); document.getElementById('st').innerText = "Готов"; }
async function rMon(){ if(!curVid) return alert("Загрузи MP4!"); document.getElementById('st').innerText = "🎞️ Монтаж..."; let r = await window.pywebview.api.ai_video_edit(curVid, document.getElementById('cm').checked, document.getElementById('cz').checked); r.startsWith("ERROR") ? alert(r) : document.getElementById('monout').src = r; document.getElementById('st').innerText = "Готов"; }
</script></body></html>"""
    return (html
            .replace("__TAHOE__", bg_tahoe)
            .replace("__SEQUOIA__", bg_sequoia)
            .replace("__MOJAVE__", bg_mojave)
            .replace("__HIGHSIERRA__", bg_highsierra))

if __name__ == '__main__':
    api = AIStudioAPI()
    html_out = os.path.join(BASE_DIR, "index.html")
    with open(html_out, "w", encoding="utf-8") as f:
        f.write(get_html())
    window = webview.create_window('OmniGlass Studio • Liquid Glass', url=html_out, js_api=api, width=1160, height=760)
    window.events.closed += api.unload_all
    webview.start(http_server=True)















