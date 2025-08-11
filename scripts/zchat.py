# scripts/zchat.py — ZAgent chat orchestrator (identity-enforced)
import os, sys, json, time, subprocess, pathlib, re, threading, textwrap

FRAMES_THINK = ["💬","🧭","🧠","⚙️","🧪","🚀","✨"]
FRAMES_RUN   = ["⏳","⌛","⏳","⌛","⏳","⌛"]

def enable_ansi():
    if os.name != "nt": return True
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        h = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint()
        if kernel32.GetConsoleMode(h, ctypes.byref(mode)):
            new = mode.value | 0x0004
            kernel32.SetConsoleMode(h, new)
            return True
    except Exception:
        pass
    return False

ANSI_OK = enable_ansi() and not os.environ.get("NO_COLOR")
def color(code): return code if ANSI_OK else ""
RESET  = color("\033[0m")
COLORS = {"yellow": color("\033[33m"), "cyan": color("\033[36m"), "magenta":color("\033[35m"), "green":color("\033[32m"), "white":color("\033[37m")}
def printc(msg, c="white", end="\n"): sys.stdout.write(COLORS.get(c,"")+msg+RESET+end); sys.stdout.flush()
def color_for_agent(agent): return {"build-buddy":"yellow","researcher":"cyan","operator":"magenta","intent":"green"}.get(agent,"white")

class Spinner:
    def __init__(self, frames, label="working…", color="white"):
        self.frames=frames; self.label=label; self.color=color
        self._stop=threading.Event(); self._t=threading.Thread(target=self._run, daemon=True)
    def _run(self):
        i=0
        while not self._stop.is_set():
            sys.stdout.write("\r"+COLORS.get(self.color,"")+self.frames[i%len(self.frames)]+" "+self.label+RESET)
            sys.stdout.flush(); time.sleep(0.16); i+=1
    def start(self): self._t.start()
    def stop(self):
        self._stop.set(); self._t.join(timeout=0.2)
        sys.stdout.write("\r"+" "*(len(self.label)+4)+"\r"); sys.stdout.flush()

def find_root(cwd):
    p = pathlib.Path(cwd).resolve()
    for d in [p, *p.parents]:
        if (d/".zagent").exists(): return d
    return p

def read(path, default=""):
    try: return pathlib.Path(path).read_text(encoding="utf-8")
    except: return default

# ---------- Identity prelude ----------
def identity_prelude(root):
    return read(root/".zagent/policies/identity.md", default="""
You are ZAgent, Rob's local CLI assistant. Never claim to be Claude/Anthropic/OpenAI UI. If asked, model name is GPT-5 Thinking.
""").strip()

def compose_system(root, policy_text):
    ident = identity_prelude(root)
    return ident + "\n\n" + (policy_text or "")

# ---------- HTTP chat ----------
def _api_base_and_key():
    base = os.environ.get("COMPAT_BASE_URL") or "https://api.openrouter.ai/v1"
    key  = os.environ.get("COMPAT_API_KEY")
    if not key:
        base = os.environ.get("OPENAI_BASE_URL","https://api.openai.com/v1")
        key  = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("No API key set. Set COMPAT_API_KEY or OPENAI_API_KEY.")
    return base, key

def llm_chat(system, user_payload, model=None, temperature=0):
    base, key = _api_base_and_key()
    if not model: model = os.environ.get("CHAT_MODEL","z-ai/glm-4.5-air:free")
    import urllib.request, urllib.error
    url = base.rstrip("/") + "/chat/completions"
    messages = [{"role":"system","content":system},{"role":"user","content":json.dumps(user_payload)}]
    data = json.dumps({"model":model,"messages":messages,"temperature":temperature})
    req = urllib.request.Request(url, data=data.encode("utf-8"), method="POST")
    req.add_header("Content-Type","application/json"); req.add_header("Authorization", f"Bearer {key}")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            js = json.loads(resp.read().decode("utf-8"))
        content = js["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8',errors='ignore')}")
    # post-filter: prevent brand confusion if model went off-script
    content = re.sub(r"\bI'?m\s+Claude\b.*", "I'm ZAgent.", content, flags=re.I)
    # try to extract JSON
    m = re.search(r"\{.*\}", content, re.S)
    if not m: raise RuntimeError("Model returned no JSON.")
    return json.loads(m.group(0))

# ---------- Repo context ----------
def git_status(root):
    try: return subprocess.check_output(["git","-c","color.ui=never","status","--porcelain"], cwd=root, text=True, stderr=subprocess.DEVNULL).strip()[:2000]
    except Exception: return ""

def git_recent(root):
    try: return subprocess.check_output(["git","--no-pager","log","--oneline","-n","10"], cwd=root, text=True, stderr=subprocess.DEVNULL).strip()
    except Exception: return ""

def snapshot_repo(root, max_files=120, max_bytes=4000):
    files=[]; important=["README.md","package.json","pyproject.toml","requirements.txt","scripts/zchat.py",".zagent/policies/router_system.md"]
    for p in root.rglob("*"):
        if len(files)>=max_files: break
        if p.is_file() and ".git" not in p.parts and p.stat().st_size < 256_000:
            rel=str(p.relative_to(root)).replace("\\","/"); files.append(rel)
    picks=set([f for f in files if f in important])
    for f in files:
        if len(picks)>=12: break
        if f.endswith((".md",".yaml",".yml",".json",".py",".ts",".tsx",".js")) and "/node_modules/" not in f:
            picks.add(f)
    content={}
    for f in picks:
        try:
            txt=(root/f).read_text(encoding="utf-8",errors="ignore"); content[f]=txt[:max_bytes]
        except Exception: pass
    return {"repo": root.name, "git_recent": git_recent(root), "tree": files[:max_files], "files": content}

# ---------- Policies ----------
def router_decide(root, history):
    pol = read(root/".zagent/policies/router_system.md") or "Return JSON decision with agent/profile/command/mode/parallel/report/task and reply."
    system = compose_system(root, pol)
    ctx = {"repo": root.name, "git_status": git_status(root)}
    return llm_chat(system, {"history":history[-10:], "repo":ctx})

def intent_questions(root, message):
    pol = read(root/".zagent/policies/intent_questions.md") or "Return {reason, questions:[]}. Keep 2-4 precise questions."
    system = compose_system(root, pol)
    return llm_chat(system, {"message":message, "repo":root.name})

def intent_decider(root, message, answers):
    pol = read(root/".zagent/policies/intent_decider.md") or "Return full decision JSON for routing after clarification."
    system = compose_system(root, pol)
    return llm_chat(system, {"message":message, "answers":answers, "repo":root.name})

def research_report(root, user_message):
    pol = read(root/".zagent/policies/research_report.md") or "Return JSON report {title,summary,findings,recommendations,next_steps,optional_tasks}."
    system = compose_system(root, pol)
    snap = snapshot_repo(root)
    return llm_chat(system, {"user_message":user_message, "repo_snapshot":snap}, temperature=0)

# ---------- Tasks / subprocess ----------
def write_task(root, task):
    tmpd = root/".zagent/tmp"; tmpd.mkdir(parents=True, exist_ok=True)
    name = f"chat-task-{int(time.time())}.yaml"; path = tmpd/name
    try:
        import yaml; yaml.safe_dump(task, open(path,"w",encoding="utf-8"), sort_keys=False, allow_unicode=True)
    except Exception:
        with open(path,"w",encoding="utf-8") as f:
            def emit(key, val):
                if isinstance(val, list):
                    f.write(f"{key}:\n"); [f.write(f"  - {it}\n") for it in val]
                else: f.write(f"{key}: {val}\n")
            for k in ["goal","user_story","acceptance_criteria","endpoints","models","constraints","deliverables"]:
                v = task.get(k); if v: emit(k,v)
    return str(path)

def run_cli(root, agent, decision):
    profile = decision.get("profile","dev"); command = decision.get("command","tasks")
    mode = decision.get("mode","supervised"); parallel = int(decision.get("parallel",1))
    task = decision.get("task") or {}

    envp = root/(".zagent/env/.env.%s" % profile)
    if envp.exists():
        for line in envp.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#"): continue
            if "=" in s:
                k,v = s.split("=",1); os.environ[k.strip()] = v.strip()

    cfgp = root/".zagent/config.yaml"
    if cfgp.exists():
        raw = cfgp.read_text(encoding="utf-8")
        raw2 = re.sub(r"default_agent:\s*\S+","default_agent: "+agent, raw)
        if raw2 != raw: cfgp.write_text(raw2,encoding="utf-8")

    task_path = write_task(root, task) if task else str((root/"tasks/sample.yaml").resolve())

    args=[]
    if command == "verify":
        args = ["verify","--task", task_path, "--repo", str(root)]
    elif command == "pr":
        args = ["pr","--task", task_path, "--repo", str(root), "--parallel", str(parallel), "--web"]
    else:
        args = ["tasks","--run", task_path, "--repo", str(root)]
        args += ["--auto"] if mode == "auto" else ["--supervised"]
        if parallel > 1: args += ["--parallel", str(parallel)]

    py = os.environ.get("PY312") or os.path.join(os.environ.get("LocalAppData",""),"Programs","Python","Python312","python.exe")
    if not os.path.exists(py): py = "py"

    spin = Spinner(FRAMES_RUN, label="running…", color=color_for_agent(agent)); spin.start()
    try:
        proc = subprocess.Popen([py,"-m","zagent.cli", *args], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in iter(proc.stdout.readline, ""):
            if line: print(line.rstrip())
            if proc.poll() is not None: break
        rc = proc.wait()
    finally:
        spin.stop()
    return rc

def pretty_block(title, items):
    if not items: return
    printc(f"\n{title}", "white")
    for i, it in enumerate(items, 1):
        wrapped = textwrap.fill(it, width=100, subsequent_indent="   ")
        print(f"  {i}. {wrapped}")

# ---------- Main loop ----------
def main():
    root = find_root(os.getcwd())
    printc(f"chat on repo: {root.name}", "white"); print("Type 'exit' to quit.\n")
    history=[]
    while True:
        try: msg = input("you> ").strip()
        except (EOFError, KeyboardInterrupt): print(); break
        if not msg: continue
        if msg.lower() in ("exit","quit","/exit"): break
        history.append({"role":"user","content":msg})

        spin = Spinner(FRAMES_THINK, label="thinking…", color="white"); spin.start()
        try:
            pol = read(root/".zagent/policies/router_system.md")
            decision = router_decide(root, history)
        except Exception as e:
            spin.stop(); printc(f"[router error] {e}", "magenta"); continue
        spin.stop()

        agent = decision.get("agent","build-buddy"); cmd = decision.get("command","tasks")
        prof  = decision.get("profile","dev"); col = color_for_agent(agent)
        reply = (decision.get("reply") or "").strip(); report = bool(decision.get("report", False))

        printc(f"{agent} ▷ {cmd} @ {prof}", col)
        if reply:
            # final post-filter in freeform replies
            reply = re.sub(r"\bI'?m\s+Claude\b.*", "I'm ZAgent.", reply, flags=re.I)
            printc(f"assistant> {reply}", col)

        if cmd == "reply":      # pure chat
            continue

        if agent == "intent":   # ask clarifiers
            try: qpack = intent_questions(root, msg)
            except Exception as e:
                printc(f"[intent questions error] {e}", "magenta"); continue
            qs = qpack.get("questions",[]) or []
            if qs:
                printc("assistant> help me clarify:", "green")
                answers={}
                for i,q in enumerate(qs,1):
                    a = input(f"q{i}> {q}\n  a{i}> ").strip(); answers[q]=a
                try: decision = intent_decider(root, msg, answers)
                except Exception as e:
                    printc(f"[intent decider error] {e}", "magenta"); continue
                agent = decision.get("agent","build-buddy"); cmd = decision.get("command","tasks")
                prof  = decision.get("profile","dev"); col = color_for_agent(agent)
                reply = (decision.get("reply") or "").strip(); report = bool(decision.get("report", False))
                printc(f"{agent} ▷ {cmd} @ {prof}", col)
                if reply:
                    reply = re.sub(r"\bI'?m\s+Claude\b.*", "I'm ZAgent.", reply, flags=re.I)
                    printc(f"assistant> {reply}", col)

        if agent == "researcher" and report:
            try:
                spin = Spinner(FRAMES_THINK, label="analyzing…", color=col); spin.start()
                rep = research_report(root, msg)
            except Exception as e:
                spin.stop(); printc(f"[research error] {e}", "magenta"); continue
            finally:
                try: spin.stop()
                except: pass

            title = rep.get("title","Research Report")
            printc(f"\n{title}", "cyan")
            print(textwrap.fill(rep.get("summary",""), width=100))
            pretty_block("Findings", rep.get("findings"))
            pretty_block("Recommendations", rep.get("recommendations"))
            pretty_block("Next steps", rep.get("next_steps"))

            opts = rep.get("optional_tasks") or []
            if opts:
                printc("\nassistant> Turn the first recommendation into a runnable task now? (y/n)", "cyan")
                yn = input("> ").strip().lower()
                if yn in ("y","yes"):
                    t = opts[0]
                    minimal = {
                        "goal": t.get("goal",""),
                        "user_story": "As a developer I want the chat CLI to be context aware.",
                        "acceptance_criteria": t.get("acceptance_criteria",[]),
                        "endpoints": [],
                        "models": [],
                        "constraints": ["tests-first"],
                        "deliverables": t.get("deliverables",[])
                    }
                    task_decision = {"agent":"build-buddy","profile": prof,"command":"tasks","mode":"supervised","parallel":1,"task": minimal}
                    rc = run_cli(root, "build-buddy", task_decision); printc(f"exit code: {rc}\n", "yellow")
            return  # stop after inline report for clarity

        rc = run_cli(root, agent, decision); printc(f"exit code: {rc}\n", col)

if __name__ == "__main__":
    main()
