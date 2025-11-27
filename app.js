const codeInput = document.getElementById("code");
const langSelect = document.getElementById("language");
const sampleSizeInput = document.getElementById("sampleSize");
const runBtn = document.getElementById("runBtn");
const sampleBtn = document.getElementById("sampleBtn");
const themeToggle = document.getElementById("themeToggle");
const repeatInput = document.getElementById("repeatCount");
const warmupInput = document.getElementById("warmupCount");
const timeoutInput = document.getElementById("timeoutSec");
const javaHeapInput = document.getElementById("javaHeapMb");

const staticTimeEl = document.getElementById("staticTime");
const staticSpaceEl = document.getElementById("staticSpace");
const staticReasonEl = document.getElementById("staticReason");
const empiricalTimeEl = document.getElementById("empiricalTime");
const empiricalSpaceEl = document.getElementById("empiricalSpace");
const runtimeEl = document.getElementById("runtime");
const memoryEl = document.getElementById("memory");
const statusEl = document.getElementById("status");
const tableBody = document.querySelector("#table tbody");
const chart = document.getElementById("chart");
const logOutput = document.getElementById("logOutput");

const sampleCodes = {
  python: `# O(n) lookup with dictionary\n\nimport sys\n\ndef two_sum(nums, target):\n    lookup = {}\n    for i, n in enumerate(nums):\n        if target - n in lookup:\n            return [lookup[target - n], i]\n        lookup[n] = i\n    return []\n\nif __name__ == "__main__":\n    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1000\n    nums = list(range(n))\n    target = n - 1\n    res = two_sum(nums, target)\n    print(res)\n`,
  java: `import java.util.*;\n\npublic class TwoSum {\n    // O(n) hash map based lookup\n    public static int[] twoSum(int[] nums, int target) {\n        Map<Integer, Integer> map = new HashMap<>();\n        for (int i = 0; i < nums.length; i++) {\n            int need = target - nums[i];\n            if (map.containsKey(need)) return new int[]{map.get(need), i};\n            map.put(nums[i], i);\n        }\n        return new int[]{};\n    }\n\n    public static void main(String[] args) {\n        int n = args.length > 0 ? Integer.parseInt(args[0]) : 1000;\n        int[] nums = new int[n];\n        for (int i = 0; i < n; i++) nums[i] = i;\n        int[] ans = twoSum(nums, n - 1);\n        System.out.println(Arrays.toString(ans));\n    }\n}\n`,
};

function drawChart(samples) {
  chart.innerHTML = "";
  if (!samples.length) return;
  const maxTime = Math.max(...samples.map((d) => d.runtime_ms));
  if (maxTime === 0) return;

  const points = samples
    .map((d, idx) => {
      const x = (idx / Math.max(1, samples.length - 1)) * 100;
      const y = 60 - (d.runtime_ms / maxTime) * 50;
      return `${x.toFixed(2)},${y.toFixed(2)}`;
    })
    .join(" ");

  const polyline = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
  polyline.setAttribute("fill", "none");
  polyline.setAttribute("stroke", "var(--chart-2)");
  polyline.setAttribute("stroke-width", "2");
  polyline.setAttribute("points", points);
  chart.appendChild(polyline);

  samples.forEach((d, idx) => {
    const x = (idx / Math.max(1, samples.length - 1)) * 100;
    const y = 60 - (d.runtime_ms / maxTime) * 50;
    const circle = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    circle.setAttribute("cx", x.toFixed(2));
    circle.setAttribute("cy", y.toFixed(2));
    circle.setAttribute("r", "1.8");
    circle.setAttribute("fill", "var(--chart-1)");
    chart.appendChild(circle);
  });
}

function renderTable(samples) {
  tableBody.innerHTML = "";
  samples.forEach((row) => {
    const tr = document.createElement("tr");
    const timeoutLabel = row.timeout ? " (timeout)" : "";
    tr.innerHTML = `<td>${row.n ?? "-"}</td><td>${row.runtime_ms} ms${timeoutLabel}</td><td>${row.memory_mb} MB</td>`;
    tableBody.appendChild(tr);
  });
}

function updateMetrics(samples, staticEst) {
  if (!samples.length) return;
  const last = samples[samples.length - 1];
  runtimeEl.textContent = `${last.runtime_ms} ms`;
  memoryEl.textContent = `${last.memory_mb} MB`;
  statusEl.textContent = last.exit_code === 0 ? "정상 종료" : `비정상 종료 (코드 ${last.exit_code})`;

  if (staticEst) {
    staticTimeEl.textContent = staticEst.time;
    staticSpaceEl.textContent = staticEst.space;
    staticReasonEl.textContent = staticEst.reason;
    empiricalTimeEl.textContent = `${staticEst.time.replace("O(", "").replace(")", "")} (실측)`;
    empiricalSpaceEl.textContent = staticEst.space;
  }
}

function renderLog(stdout, stderr) {
  const parts = [];
  if (stdout) parts.push(`stdout:\n${stdout.trim()}`);
  if (stderr) parts.push(`stderr:\n${stderr.trim()}`);
  logOutput.textContent = parts.length ? parts.join("\n\n") : "(출력 없음)";
}

async function handleRun() {
  const code = codeInput.value.trim();
  if (!code) {
    alert("코드를 입력하세요.");
    return;
  }
  const lang = langSelect.value;
  const baseSize = Number(sampleSizeInput.value) || 1000;
  const repeatCount = Number(repeatInput.value) || 3;
  const warmupCount = Number(warmupInput.value) || 0;
  const timeoutSec = Number(timeoutInput.value) || 8;
  const javaHeapMb = Number(javaHeapInput.value) || 256;

  staticTimeEl.textContent = "-";
  staticSpaceEl.textContent = "-";
  staticReasonEl.textContent = "-";
  empiricalTimeEl.textContent = "-";
  empiricalSpaceEl.textContent = "-";

  runtimeEl.textContent = "실행 중...";
  memoryEl.textContent = "측정 중...";
  statusEl.textContent = "샌드박스 실행";
  tableBody.innerHTML = "";
  chart.innerHTML = "";
  logOutput.textContent = "실행 중...";

  try {
    const res = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, language: lang, sampleSize: baseSize, repeatCount, warmupCount, timeoutSec, javaHeapMb }),
    });
    const data = await res.json();

    if (data.status !== "ok") {
      statusEl.textContent = data.status === "compile_error" ? "컴파일 실패" : "실행 실패";
      runtimeEl.textContent = "-";
      memoryEl.textContent = "-";
      if (data.compile) {
        renderTable([{ n: "-", runtime_ms: "-", memory_mb: "-", timeout: false }]);
        staticReasonEl.textContent = data.compile.stderr || "컴파일 오류";
        renderLog(data.compile.stdout, data.compile.stderr);
      }
      return;
    }

    const samples = data.samples || [];
    drawChart(samples);
    renderTable(samples);
    updateMetrics(samples, data.static);
    if (samples.length) {
      const last = samples[samples.length - 1];
      renderLog(last.stdout, last.stderr);
    } else {
      logOutput.textContent = "(출력 없음)";
    }
  } catch (err) {
    console.error(err);
    statusEl.textContent = "요청 실패";
    runtimeEl.textContent = "-";
    memoryEl.textContent = "-";
    logOutput.textContent = err?.message || "요청 실패";
  }
}

function loadSample() {
  const lang = langSelect.value;
  codeInput.value = sampleCodes[lang] || sampleCodes.python;
}

runBtn.addEventListener("click", handleRun);
sampleBtn.addEventListener("click", loadSample);
themeToggle.addEventListener("click", () => {
  document.documentElement.classList.toggle("dark");
});

// initialize
loadSample();
