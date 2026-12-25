/* W41IT audio/video sustained-throughput overlay */

const THROUGHPUT_REFRESH_MS = 5 * 60_000;

const THROUGHPUT_TARGETS = [
  {
    kind: "audio",
    panel: ".r2-history-panel",
    chart: "r2-chart"
  },
  {
    kind: "video",
    panel: ".video-fetch-panel",
    chart: "video-fetch-chart"
  }
];


function throughputCssVar(name) {
  return getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();
}


function installThroughputUi(target) {
  const panel = document.querySelector(target.panel);

  if (!panel) {
    return;
  }

  const heading = panel.querySelector("h2");

  if (heading) {
    heading.textContent =
      "Latency & sustained throughput — last 24 hours";
  }

  const legend = panel.querySelector(".legend");
  const legendId = `${target.kind}-throughput-legend`;

  if (legend && !document.getElementById(legendId)) {
    const item = document.createElement("span");
    item.id = legendId;
    item.innerHTML = `
      <i class="legend-dot" style="background: var(--green)"></i>
      Throughput
    `;
    legend.appendChild(item);
  }

  const meta = panel.querySelector(".delivery-panel-meta");
  const valueId = `${target.kind}-throughput-now`;

  if (meta && !document.getElementById(valueId)) {
    const metric = document.createElement("div");
    metric.className = "big-number delivery-average";
    metric.id = `${target.kind}-throughput-metric`;
    metric.innerHTML = `
      <strong id="${valueId}">—</strong>
      <span>MiB/s average</span>
    `;
    meta.appendChild(metric);
  }
}


function installSplitTooltipMode() {
  const modes = Chart?.Interaction?.modes;

  if (!modes || modes.w41itDeliverySplit) {
    return;
  }

  modes.w41itDeliverySplit = function(
    chart,
    event,
    options,
    useFinalPosition
  ) {
    // Throughput is intentionally sparse. Only open its tooltip when the
    // pointer is actually over one of the visible green sample points.
    const pointHits = modes.point(
      chart,
      event,
      {
        ...options,
        axis: "xy",
        intersect: true
      },
      useFinalPosition
    ).filter(item =>
      chart.data.datasets[item.datasetIndex]?.w41itThroughput === true
    );

    if (pointHits.length) {
      return [pointHits[0]];
    }

    // Everywhere else preserve the original latency behaviour: one tooltip
    // at the nearest time index containing Average + Worst together.
    return modes.index(
      chart,
      event,
      {
        ...options,
        axis: "x",
        intersect: false
      },
      useFinalPosition
    ).filter(item =>
      chart.data.datasets[item.datasetIndex]?.w41itThroughput !== true
    );
  };
}


function tooltipHasThroughput(context) {
  return Boolean(
    context?.tooltip?.dataPoints?.some(
      item => item.dataset?.w41itThroughput === true
    )
  );
}


function ensureThroughputDataset(chart) {
  if (!chart) {
    return null;
  }

  installSplitTooltipMode();

  chart.options.scales.yThroughput = {
    type: "linear",
    position: "right",
    beginAtZero: true,
    border: { display: false },
    grid: { drawOnChartArea: false },
    ticks: {
      color: "#b8bfd1",
      font: { size: 11, weight: "500" },
      padding: 6,
      callback: value => `${value} MiB/s`
    }
  };

  let dataset = chart.data.datasets.find(
    item => item.w41itThroughput === true
  );

  if (!dataset) {
    dataset = {
      label: "Throughput",
      data: [],
      yAxisID: "yThroughput",
      borderColor: throughputCssVar("--green"),
      backgroundColor: throughputCssVar("--green"),
      borderWidth: 2,
      pointRadius: 2,
      pointHoverRadius: 6,
      pointHitRadius: 12,
      tension: 0.25,
      spanGaps: true,
      w41itThroughput: true
    };
    chart.data.datasets.push(dataset);
  }

  // Keep the latency tooltip working exactly as before, but give each green
  // throughput point its own single-series tooltip instead of mixing units.
  chart.options.plugins.tooltip.mode = "w41itDeliverySplit";
  chart.options.plugins.tooltip.intersect = false;
  chart.options.plugins.tooltip.position = "nearest";
  chart.options.plugins.tooltip.borderColor = context =>
    tooltipHasThroughput(context)
      ? throughputCssVar("--green")
      : "rgba(255,255,255,.72)";
  chart.options.plugins.tooltip.callbacks = {
    title(items) {
      const first = items[0];
      const label = first?.label ?? "";

      return first?.dataset?.w41itThroughput === true
        ? `Throughput · ${label}`
        : label;
    },

    label(context) {
      const value = context.parsed?.y;

      if (!Number.isFinite(value)) {
        return `${context.dataset.label}: —`;
      }

      if (context.dataset.w41itThroughput === true) {
        return `Average throughput: ${value.toFixed(2)} MiB/s`;
      }

      return `${context.dataset.label}: ${Math.round(value)} ms`;
    }
  };

  return dataset;
}


function throughputStatusColor(status) {
  switch (String(status ?? "UNKNOWN").toUpperCase()) {
    case "GOOD":
      return throughputCssVar("--green");
    case "SLOW":
      return throughputCssVar("--yellow");
    case "UNSTABLE":
      return throughputCssVar("--red");
    default:
      return throughputCssVar("--muted");
  }
}


function throughputAverage(item) {
  const average = Number(item?.avgMibps);

  if (Number.isFinite(average)) {
    return average;
  }

  // Backward compatibility for older one-sample history entries.
  const legacy = Number(item?.mibps);
  return Number.isFinite(legacy) ? legacy : null;
}


function updateThroughputMetric(target, latest) {
  const valueElement = document.getElementById(
    `${target.kind}-throughput-now`
  );
  const metric = document.getElementById(
    `${target.kind}-throughput-metric`
  );

  if (!valueElement || !metric) {
    return;
  }

  const average = throughputAverage(latest);
  valueElement.textContent = Number.isFinite(average)
    ? average.toFixed(average < 1 ? 2 : 1)
    : "—";
  valueElement.style.color =
    throughputStatusColor(latest?.status);

  const count = Number(latest?.sampleCount);

  metric.title = [
    String(latest?.status ?? "UNKNOWN").toUpperCase(),
    Number.isFinite(count) ? `${count} sampled files` : null,
    Number.isFinite(average)
      ? `${average.toFixed(2)} MiB/s average`
      : null
  ].filter(Boolean).join(" · ");
}


function alignThroughputHistory(chart, history) {
  const byLabel = new Map();

  for (const item of history) {
    const label = item?.label;
    const value = throughputAverage(item);

    if (typeof label === "string" && Number.isFinite(value)) {
      byLabel.set(label, value);
    }
  }

  return chart.data.labels.map(
    label => byLabel.has(label) ? byLabel.get(label) : null
  );
}


function plotThroughput(target) {
  const chart = window.Chart?.getChart(target.chart);
  if (!chart || !target.history) return;
  const dataset = ensureThroughputDataset(chart);
  dataset.data = alignThroughputHistory(chart, target.history);
  chart.update();
}

async function fetchThroughput(target) {
  try {
    const payload = await readFeed(`${target.kind}-throughput.json`);
    const stamp = parseTimestamp(payload?.generated);
    if (!stamp || Date.now() - stamp.getTime() > 45 * 60_000) {
      throw new Error("No recent throughput samples");
    }
    target.history = Array.isArray(payload.history) ? payload.history : [];
    updateThroughputMetric(target, payload.latest);
  } catch (error) {
    console.warn(`${target.kind} throughput unavailable`, error);
    target.history = [];
    updateThroughputMetric(target, {});
  }
  plotThroughput(target);
}

// The health feed and throughput files can finish loading in either order.
document.addEventListener("monitor:updated", () => THROUGHPUT_TARGETS.forEach(plotThroughput));
THROUGHPUT_TARGETS.forEach(installThroughputUi);
THROUGHPUT_TARGETS.forEach(fetchThroughput);
setInterval(() => THROUGHPUT_TARGETS.forEach(fetchThroughput), THROUGHPUT_REFRESH_MS);
