#!/usr/bin/env python3
import http.server
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
import ast
import shlex


ROOT = Path(__file__).resolve().parent
DEFAULT_JAVA_HEAP_MB = 256


def _memory_mb_from_rusage(maxrss: float) -> float:
  # On macOS ru_maxrss is in bytes, on Linux it's in kilobytes.
  if sys.platform == "darwin":
    return maxrss / (1024 * 1024)
  return maxrss / 1024


def analyze_python(code: str):
  """Rudimentary AST-based complexity guess for Python."""
  try:
    tree = ast.parse(code)
  except SyntaxError as exc:
    return {
      "time": "O(?)",
      "space": "O(?)",
      "reason": f"파싱 실패: {exc}",
    }

  class Analyzer(ast.NodeVisitor):
    def __init__(self):
      self.loop_depth = 0
      self.max_loop_depth = 0
      self.has_sort = False
      self.has_recursion = False
      self.current_fn = []
      self.allocates_collection = False
      self.synthetic_loop = False

    def generic_visit(self, node):
      return super().generic_visit(node)

    def visit_For(self, node):
      self.loop_depth += 1
      self.max_loop_depth = max(self.max_loop_depth, self.loop_depth)
      self.generic_visit(node)
      self.loop_depth -= 1

    def visit_While(self, node):
      self.loop_depth += 1
      self.max_loop_depth = max(self.max_loop_depth, self.loop_depth)
      self.generic_visit(node)
      self.loop_depth -= 1

    def visit_Call(self, node):
      # detect sort/sorted
      if isinstance(node.func, ast.Name) and node.func.id == "sorted":
        self.has_sort = True
      if isinstance(node.func, ast.Attribute) and node.func.attr == "sort":
        self.has_sort = True
      # sum(range(n)) 등 빌트인 반복 패턴
      if isinstance(node.func, ast.Name) and node.func.id in {"sum", "list", "tuple"}:
        for arg in node.args:
          if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name) and arg.func.id == "range":
            self.synthetic_loop = True
      # recursion: call to same function name in current frame
      if self.current_fn:
        callee = None
        if isinstance(node.func, ast.Name):
          callee = node.func.id
        elif isinstance(node.func, ast.Attribute):
          callee = node.func.attr
        if callee and callee in self.current_fn:
          self.has_recursion = True
      self.generic_visit(node)

    def visit_FunctionDef(self, node):
      self.current_fn.append(node.name)
      self.generic_visit(node)
      self.current_fn.pop()

    def visit_List(self, node):
      self.allocates_collection = True
      self.generic_visit(node)

    def visit_Dict(self, node):
      self.allocates_collection = True
      self.generic_visit(node)

    def visit_Set(self, node):
      self.allocates_collection = True
      self.generic_visit(node)

    def visit_ListComp(self, node):
      self.allocates_collection = True
      self.loop_depth += len(node.generators)
      self.max_loop_depth = max(self.max_loop_depth, self.loop_depth)
      self.generic_visit(node)
      self.loop_depth -= len(node.generators)

  analyzer = Analyzer()
  analyzer.visit(tree)
  if analyzer.synthetic_loop:
    analyzer.max_loop_depth = max(analyzer.max_loop_depth, 1)

  if analyzer.has_sort:
    time_c = "O(n log n)"
    reason = "정렬 호출 감지(sorted/sort)."
  elif analyzer.max_loop_depth >= 3:
    time_c = "O(n^3)"
    reason = "3중 루프 이상 감지."
  elif analyzer.max_loop_depth == 2:
    time_c = "O(n^2)"
    reason = "중첩 루프 감지."
  elif analyzer.has_recursion:
    time_c = "O(n)"
    reason = "재귀 호출 감지."
  elif analyzer.max_loop_depth == 1:
    time_c = "O(n)"
    reason = "단일 루프 감지."
  else:
    time_c = "O(1)"
    reason = "주요 반복/정렬/재귀 없음."

  space_c = "O(1)"
  if analyzer.allocates_collection:
    space_c = "O(n)"
    reason += " 컬렉션 할당 감지."
  if analyzer.has_recursion:
    space_c = "O(n)"
    reason += " 재귀 스택."

  return {"time": time_c, "space": space_c, "reason": reason}


def analyze_java(code: str):
  """Lightweight heuristic for Java (regex-based; not a full parser)."""
  lower = code.lower()
  loops = len(re.findall(r"\bfor\s*\(|\bwhile\s*\(", lower))
  sorts = bool(re.search(r"arrays\.sort|collections\.sort|stream\(\)\.sorted|sort\(", lower))
  # naive recursion: method name appears as call
  m = re.search(r"(public|private|protected)?\s*(static\s+)?\w+\s+(\w+)\s*\(", code)
  recursion = False
  if m:
    name = re.escape(m.group(3))
    call_re = re.compile(r"\b" + name + r"\s*\(")
    recursion = len(call_re.findall(code)) > 1

  allocations = bool(re.search(r"new\s+(int|double|float|long|String)\[|new\s+\w+List|new\s+HashMap|new\s+ArrayList", code))

  if sorts:
    time_c = "O(n log n)"
    reason = "정렬 호출 감지(Arrays.sort/Collections.sort 등)."
  elif loops >= 2:
    time_c = "O(n^2)"
    reason = "중첩 루프 감지."
  elif recursion:
    time_c = "O(n)"
    reason = "재귀 호출 감지."
  elif loops == 1:
    time_c = "O(n)"
    reason = "단일 루프 감지."
  else:
    time_c = "O(1)"
    reason = "주요 반복/정렬/재귀 없음."

  space_c = "O(1)"
  if allocations:
    space_c = "O(n)"
    reason += " 컬렉션/배열 할당 감지."
  if recursion:
    space_c = "O(n)"
    reason += " 재귀 스택."

  return {"time": time_c, "space": space_c, "reason": reason}


def _execute(cmd, cwd, timeout_s=5):
  import resource

  mem_limit = 512 * 1024 * 1024  # 512MB

  def _limit():
    # Hard caps for child process.
    try:
      resource.setrlimit(resource.RLIMIT_AS, (mem_limit, mem_limit))
      resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
      # CPU seconds cap as a guardrail (separate from wallclock timeout).
      resource.setrlimit(resource.RLIMIT_CPU, (timeout_s + 1, timeout_s + 1))
    except Exception:
      # On some hosts limits may not be allowed; fail open rather than abort execution.
      pass

  before = resource.getrusage(resource.RUSAGE_CHILDREN)
  start = time.perf_counter()
  try:
    proc = subprocess.run(
      cmd,
      cwd=cwd,
      capture_output=True,
      text=True,
      timeout=timeout_s,
      preexec_fn=_limit,
    )
    timed_out = False
  except subprocess.TimeoutExpired as exc:
    proc = exc
    timed_out = True
  except Exception as exc:  # safety net
    elapsed_ms = (time.perf_counter() - start) * 1000
    return {
      "exit_code": -1,
      "runtime_ms": round(elapsed_ms, 2),
      "memory_mb": 0.0,
      "stdout": "",
      "stderr": str(exc),
      "timeout": False,
    }

  elapsed_ms = (time.perf_counter() - start) * 1000
  after = resource.getrusage(resource.RUSAGE_CHILDREN)
  mem_mb = _memory_mb_from_rusage(after.ru_maxrss)

  stdout = getattr(proc, "stdout", "") or ""
  stderr = getattr(proc, "stderr", "") or ""

  return {
    "exit_code": getattr(proc, "returncode", -1),
    "runtime_ms": round(elapsed_ms, 2),
    "memory_mb": round(mem_mb, 2),
    "stdout": stdout[-4000:],
    "stderr": stderr[-4000:],
    "timeout": timed_out,
  }


def _aggregate_runs(runs):
  if not runs:
    return {}
  avg_runtime = sum(r["runtime_ms"] for r in runs) / len(runs)
  avg_mem = sum(r["memory_mb"] for r in runs) / len(runs)
  exit_code = runs[-1]["exit_code"]
  stdout = runs[-1].get("stdout", "")
  stderr = runs[-1].get("stderr", "")
  timeout = any(r.get("timeout") for r in runs)
  return {
    "runtime_ms": round(avg_runtime, 2),
    "memory_mb": round(avg_mem, 2),
    "exit_code": exit_code,
    "stdout": stdout,
    "stderr": stderr,
    "timeout": timeout,
  }


def _run_python(code: str, samples, repeat_count: int, warmup_count: int, timeout_s: int):
  results = []
  with tempfile.TemporaryDirectory(prefix="py-run-") as tmp:
    script_path = Path(tmp) / "main.py"
    script_path.write_text(code, encoding="utf-8")

    for n in samples:
      cmd = [sys.executable, str(script_path), str(n)]

      # warmup runs (discarded)
      for _ in range(warmup_count):
        _execute(cmd, cwd=tmp, timeout_s=timeout_s)

      runs = [_execute(cmd, cwd=tmp, timeout_s=timeout_s) for _ in range(repeat_count)]
      agg = _aggregate_runs(runs)
      agg["n"] = n
      results.append(agg)
  return results


def _extract_java_class_name(code: str) -> str:
  match = re.search(r"public\s+class\s+(\w+)", code)
  if match:
    return match.group(1)
  match = re.search(r"class\s+(\w+)", code)
  if match:
    return match.group(1)
  return "Main"


def _java_opts(heap_mb: int):
  heap_mb = max(64, min(heap_mb, 2048))
  return ["-Xms32m", f"-Xmx{heap_mb}m"]


def _run_java(code: str, samples, repeat_count: int, warmup_count: int, timeout_s: int, heap_mb: int):
  results = []
  with tempfile.TemporaryDirectory(prefix="java-run-") as tmp:
    class_name = _extract_java_class_name(code)
    java_file = Path(tmp) / f"{class_name}.java"
    java_file.write_text(code, encoding="utf-8")

    compile_res = _execute(["javac", str(java_file)], cwd=tmp, timeout_s=max(timeout_s, 8))
    if compile_res["exit_code"] != 0:
      return {"compile_error": compile_res}

    opts = _java_opts(heap_mb)
    for n in samples:
      cmd = ["java", *opts, "-cp", str(tmp), class_name, str(n)]
      for _ in range(warmup_count):
        _execute(cmd, cwd=tmp, timeout_s=timeout_s)
      runs = [_execute(cmd, cwd=tmp, timeout_s=timeout_s) for _ in range(repeat_count)]
      agg = _aggregate_runs(runs)
      agg["n"] = n
      results.append(agg)
  return results


def run_code(
  language: str,
  code: str,
  sample_size: int,
  repeat_count: int = 3,
  warmup_count: int = 1,
  timeout_s: int = 10,
  java_heap_mb: int = DEFAULT_JAVA_HEAP_MB,
):
  if not code.strip():
    return {"error": "코드가 비어 있습니다."}

  sample_size = max(1, min(sample_size, 1_000_000))
  samples = sorted({max(1, int(sample_size * m)) for m in (0.25, 0.5, 1)})

  repeat_count = max(1, min(repeat_count, 20))
  warmup_count = max(0, min(warmup_count, 10))
  timeout_s = max(1, min(timeout_s, 30))

  static_est = analyze_python(code) if language == "python" else analyze_java(code)

  if language == "java":
    run_res = _run_java(code, samples, repeat_count, warmup_count, timeout_s, java_heap_mb)
  else:
    run_res = _run_python(code, samples, repeat_count, warmup_count, timeout_s)

  if isinstance(run_res, dict) and run_res.get("compile_error"):
    return {"status": "compile_error", "compile": run_res["compile_error"], "samples": [], "static": static_est}

  runtime_ms = run_res[-1]["runtime_ms"] if run_res else None
  memory_mb = run_res[-1]["memory_mb"] if run_res else None

  return {
    "status": "ok",
    "samples": run_res,
    "runtime_ms": runtime_ms,
    "memory_mb": memory_mb,
    "static": static_est,
  }


class Handler(http.server.SimpleHTTPRequestHandler):
  def do_POST(self):
    if self.path != "/api/run":
      self.send_error(404, "Not Found")
      return

    length = int(self.headers.get("Content-Length", "0"))
    body = self.rfile.read(length)
    try:
      payload = json.loads(body)
    except json.JSONDecodeError:
      self.send_error(400, "Invalid JSON")
      return

    language = (payload.get("language") or "python").lower()
    code = payload.get("code") or ""
    sample_size = int(payload.get("sampleSize") or 1000)
    repeat_count = int(payload.get("repeatCount") or 3)
    warmup_count = int(payload.get("warmupCount") or 1)
    timeout_s = int(payload.get("timeoutSec") or 10)
    java_heap_mb = int(payload.get("javaHeapMb") or DEFAULT_JAVA_HEAP_MB)

    result = run_code(language, code, sample_size, repeat_count, warmup_count, timeout_s, java_heap_mb)

    data = json.dumps(result).encode("utf-8")
    self.send_response(200)
    self.send_header("Content-Type", "application/json; charset=utf-8")
    self.send_header("Content-Length", str(len(data)))
    self.end_headers()
    self.wfile.write(data)


def main():
  port = int(os.environ.get("PORT", "8000"))
  handler = lambda *args, **kwargs: Handler(*args, directory=str(ROOT), **kwargs)
  with http.server.ThreadingHTTPServer(("0.0.0.0", port), handler) as httpd:
    print(f"Serving on http://localhost:{port}")
    httpd.serve_forever()


if __name__ == "__main__":
  main()
