/* ============================================================
   W41IT MONITOR — REAL DATA FRONTEND
============================================================ */

const FEED_BASE =
  "https://pub-f93da3b792414f4f956efd99de4dcc0a.r2.dev/site-monitor/live/";

const REFRESH_MS = 60_000;
const STALE_AFTER_MS = 10 * 60_000;

let visitsChart;
let pageLoadChart;
let r2Chart;
let videoFetchChart;
let audioProbeHealthChart;
let videoProbeHealthChart;
let lastGoodData = null;
let refreshFailed = false;
let excludeBots = false;


/* ============================================================
   HELPERS
============================================================ */

function cssVar(name) {
  return getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();
}


function setText(id, value) {
  const element =
    document.getElementById(id);

  if (element) {
    element.textContent = value;
  }
}


function formatMs(value) {
  return Number.isFinite(value)
    ? `${Math.round(value)} ms`
    : "—";
}


function formatNumber(value) {
  return Number.isFinite(value)
    ? value.toLocaleString()
    : "—";
}


function averageFinite(values) {
  if (!Array.isArray(values)) {
    return null;
  }

  const usable =
    values.filter(Number.isFinite);

  if (!usable.length) {
    return null;
  }

  return (
    usable.reduce(
      (sum, value) => sum + value,
      0
    ) /
    usable.length
  );
}


function parseTimestamp(value) {
  if (!value) {
    return null;
  }

  const date = new Date(value);

  return Number.isNaN(
    date.getTime()
  )
    ? null
    : date;
}


function relativeAge(date) {
  if (!date) {
    return "unknown";
  }

  const seconds = Math.max(
    0,
    Math.floor(
      (
        Date.now() -
        date.getTime()
      ) / 1000
    )
  );

  if (seconds < 60) {
    return `${seconds}s ago`;
  }

  const minutes =
    Math.floor(
      seconds / 60
    );

  if (minutes < 60) {
    return `${minutes}m ago`;
  }

  const hours =
    Math.floor(
      minutes / 60
    );

  return `${hours}h ago`;
}


function statusColor(status) {
  switch (status) {
    case "UP":
      return cssVar(
        "--green"
      );

    case "UNSTABLE":
      return cssVar(
        "--yellow"
      );

    case "DOWN":
      return cssVar(
        "--red"
      );

    default:
      return cssVar(
        "--muted"
      );
  }
}


function combinedStorageHealth(
  audio,
  video
) {
  const audioHealth =
    audio && typeof audio === "object"
      ? audio
      : {};

  const videoHealth =
    video && typeof video === "object"
      ? video
      : {};

  if (audioHealth.combined === true) {
    return audioHealth;
  }

  const audioMs =
    Number.isFinite(audioHealth.ms)
      ? audioHealth.ms
      : null;

  const videoMs =
    Number.isFinite(videoHealth.ms)
      ? videoHealth.ms
      : null;

  const audioSuccess =
    Number.isFinite(audioHealth.successfulSamples)
      ? audioHealth.successfulSamples
      : (audioMs !== null ? 1 : 0);

  const videoSuccess =
    Number.isFinite(videoHealth.successfulSamples)
      ? videoHealth.successfulSamples
      : (videoMs !== null ? 1 : 0);

  const audioTotal =
    Number.isFinite(audioHealth.totalSamples)
      ? audioHealth.totalSamples
      : audioSuccess;

  const videoTotal =
    Number.isFinite(videoHealth.totalSamples)
      ? videoHealth.totalSamples
      : videoSuccess;

  let weightedSum = 0;
  let weightedCount = 0;

  if (
    audioMs !== null &&
    audioSuccess > 0
  ) {
    weightedSum +=
      audioMs * audioSuccess;
    weightedCount +=
      audioSuccess;
  }

  if (
    videoMs !== null &&
    videoSuccess > 0
  ) {
    weightedSum +=
      videoMs * videoSuccess;
    weightedCount +=
      videoSuccess;
  }

  const combinedMs =
    weightedCount > 0
      ? Math.round(
          weightedSum /
          weightedCount
        )
      : null;

  const totalSuccess =
    audioSuccess +
    videoSuccess;

  const totalSamples =
    audioTotal +
    videoTotal;

  const audioStatus =
    String(
      audioHealth.status ??
      "UNKNOWN"
    ).toUpperCase();

  const videoStatus =
    String(
      videoHealth.status ??
      "UNKNOWN"
    ).toUpperCase();

  let status;

  if (totalSuccess === 0) {
    status = "DOWN";
  }

  else if (
    totalSamples > 0 &&
    totalSuccess < totalSamples
  ) {
    status = "UNSTABLE";
  }

  else if (
    audioStatus === "UP" &&
    videoStatus === "UP"
  ) {
    status = "UP";
  }

  else if (
    audioStatus === "DOWN" &&
    videoStatus === "DOWN"
  ) {
    status = "DOWN";
  }

  else {
    status = "UNSTABLE";
  }

  const worstValues = [
    audioHealth.worst,
    videoHealth.worst
  ].filter(Number.isFinite);

  return {
    status,
    ms: combinedMs,
    worst:
      worstValues.length
        ? Math.max(...worstValues)
        : null,
    successfulSamples:
      totalSuccess,
    totalSamples,
    audioMs,
    videoMs,
    audioStatus,
    videoStatus,
    combined: true
  };
}


function selectedVisitValues(visits) {
  const values =
    excludeBots
      ? visits?.withoutBots
      : visits?.values;

  return Array.isArray(values)
    ? values
    : (
        Array.isArray(visits?.values)
          ? visits.values
          : []
      );
}


function selectedVisitsToday(analytics) {
  const value =
    excludeBots
      ? analytics?.visitsWithoutBots
      : analytics?.visits;

  return Number.isFinite(value)
    ? value
    : analytics?.visits;
}


function updateBotFilterControl() {
  const button =
    document.getElementById(
      "bot-filter-toggle"
    );

  if (!button) {
    return;
  }

  button.textContent =
    `Exclude bots: ${excludeBots ? "Yes" : "No"}`;

  button.setAttribute(
    "aria-pressed",
    String(excludeBots)
  );
}


/* ============================================================
   CHART OPTIONS
============================================================ */

function tooltipOptions() {
  return {
    backgroundColor:
      "#080b13",

    borderColor:
      "rgba(255,255,255,.72)",

    borderWidth: 1,

    titleColor:
      "#ffffff",

    bodyColor:
      "#e0e4ef",

    padding: 10,

    displayColors: true
  };
}


function chartOptions() {
  return {
    responsive: true,

    maintainAspectRatio: false,

    animation: {
      duration: 300
    },

    interaction: {
      mode: "index",
      intersect: false
    },

    plugins: {
      legend: {
        display: false
      },

      tooltip: tooltipOptions()
    },

    scales: {
      x: {
        border: {
          display: false
        },

        grid: {
          display: false
        },

        ticks: {
          color:
            "#b8bfd1",

          font: {
            size: 11,
            weight: "500"
          },

          maxRotation: 0,

          autoSkip: true,

          maxTicksLimit: 8
        }
      },

      y: {
        beginAtZero: true,

        border: {
          display: false
        },

        grid: {
          color:
            "rgba(255,255,255,.07)"
        },

        ticks: {
          color:
            "#b8bfd1",

          font: {
            size: 11,
            weight: "500"
          },

          padding: 6
        }
      }
    }
  };
}


/* ============================================================
   VISITS CHART
============================================================ */

function buildVisitsChart() {
  const options =
    chartOptions();

  options.scales.y.ticks.stepSize = 1;
  options.scales.y.ticks.precision = 0;

  visitsChart =
    new Chart(
      document.getElementById(
        "visits-chart"
      ),

      {
        type: "line",

        data: {
          labels: [],

          datasets: [
            {
              label:
                "Visits",

              data: [],

              borderColor:
                cssVar(
                  "--cyan"
                ),

              backgroundColor:
                "rgba(42,221,255,.14)",

              fill: true,

              tension: 0.28,

              pointRadius: 2,

              pointHoverRadius: 5,

              borderWidth: 2
            }
          ]
        },

        options
      }
    );
}


/* ============================================================
   PAGE LOAD CHART
============================================================ */

function buildPageLoadChart() {
  const options =
    chartOptions();

  options.scales.y.ticks.callback =
    value =>
      `${value}ms`;

  options.plugins.tooltip.callbacks = {
    label(context) {
      const value =
        context.parsed?.y;

      return Number.isFinite(value)
        ? `Page load: ${formatMs(value)}`
        : "Page load: —";
    }
  };

  pageLoadChart =
    new Chart(
      document.getElementById(
        "page-load-chart"
      ),

      {
        type: "line",

        data: {
          labels: [],

          datasets: [
            {
              label:
                "Page load",

              data: [],

              borderColor:
                cssVar(
                  "--purple"
                ),

              backgroundColor:
                "rgba(209,108,255,.11)",

              fill: true,

              tension: 0.28,

              borderWidth: 2,

              pointRadius: 2,

              pointHoverRadius: 5,

              spanGaps:true
            }
          ]
        },

        options
      }
    );
}


/* ============================================================
   R2 HISTORY CHART
============================================================ */

function buildR2Chart() {
  const options =
    chartOptions();

  options.scales.y.ticks.callback =
    value =>
      `${value}ms`;

  r2Chart =
    new Chart(
      document.getElementById(
        "r2-chart"
      ),

      {
        type: "line",

        data: {
          labels: [],

          datasets: [
            {
              label:
                "Average",

              data: [],

              borderColor:
                cssVar(
                  "--cyan"
                ),

              borderWidth: 2,

              pointRadius: 0,

              pointHoverRadius: 5,

              tension: 0.25
            },

            {
              label:
                "Worst",

              data: [],

              borderColor:
                cssVar(
                  "--purple"
                ),

              borderWidth: 2,

              pointRadius: 0,

              pointHoverRadius: 5,

              tension: 0.25
            }
          ]
        },

        options
      }
    );
}


/* ============================================================
   VIDEO DELIVERY CHART
============================================================ */

function buildVideoChart() {
  const options =
    chartOptions();

  options.scales.y.ticks.callback =
    value =>
      `${value}ms`;

  videoFetchChart =
    new Chart(
    document.getElementById(
      "video-fetch-chart"
    ),

    {
      type: "line",

      data: {
        labels: [],

        datasets: [
          {
            label: "Average",
            data: [],
            borderColor: cssVar("--cyan"),
            borderWidth: 2,
            pointRadius: 0,
            pointHoverRadius: 5,
            tension: 0.25
          },
          {
            label: "Worst",
            data: [],
            borderColor: cssVar("--purple"),
            borderWidth: 2,
            pointRadius: 0,
            pointHoverRadius: 5,
            tension: 0.25
          }
        ]
      },

      options
    }
  );
}


/* ============================================================
   24-HOUR PROBE HEALTH CHARTS
============================================================ */

function buildProbeHealthChart(
  canvasId
) {
  const tooltip =
    tooltipOptions();

  tooltip.callbacks = {
    title(items) {
      const label =
        items[0]?.label ?? "";
      const rangeStart =
        label.lastIndexOf(" (");

      return rangeStart >= 0
        ? label.slice(0, rangeStart)
        : label;
    },

    label(context) {
      const value =
        Number(context.raw || 0);
      const range =
        context.label.match(
          /\(([^)]+)\)$/
        )?.[1];
      const total =
        context.dataset.data.reduce(
          (sum, current) =>
            sum + Number(current || 0),
          0
        );
      const percent =
        total > 0
          ? ((value / total) * 100).toFixed(1)
          : "0.0";

      return [
        range
          ? `Range: ${range}`
          : null,
        `Samples: ${formatNumber(value)}`,
        `Share: ${percent}%`
      ].filter(Boolean);
    }
  };

  return new Chart(
    document.getElementById(
      canvasId
    ),
    {
      type: "doughnut",
      data: {
        labels: [
          "Good",
          "Slow",
          "Unstable / failed"
        ],
        datasets: [
          {
            data: [0, 0, 0],
            backgroundColor: [
              cssVar("--green"),
              cssVar("--yellow"),
              cssVar("--red")
            ],
            borderColor:
              cssVar("--panel"),
            borderWidth: 3,
            hoverOffset: 4
          }
        ]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        cutout: "70%",
        animation: {
          duration: 300
        },
        plugins: {
          legend: {
            display: false
          },
          tooltip
        }
      }
    }
  );
}


function updateProbeHealth(
  chart,
  health,
  prefix
) {
  const good =
    Number.isFinite(health?.good)
      ? health.good
      : 0;
  const slow =
    Number.isFinite(health?.slow)
      ? health.slow
      : 0;
  const unstable =
    Number.isFinite(health?.unstable)
      ? health.unstable
      : 0;
  const total =
    good + slow + unstable;
  const goodLimit =
    Number.isFinite(health?.goodThroughMs)
      ? health.goodThroughMs
      : null;
  const unstableLimit =
    Number.isFinite(health?.unstableAboveMs)
      ? health.unstableAboveMs
      : null;

  chart.data.labels = [
    goodLimit !== null
      ? `Good (≤${formatMs(goodLimit)})`
      : "Good",
    goodLimit !== null && unstableLimit !== null
      ? `Slow (${formatMs(goodLimit)}–${formatMs(unstableLimit)})`
      : "Slow",
    unstableLimit !== null
      ? `Unstable / failed (>${formatMs(unstableLimit)})`
      : "Unstable / failed"
  ];

  chart.data.datasets[0].data = [
    good,
    slow,
    unstable
  ];
  chart.update();

  setText(
    `${prefix}-health-percent`,
    total > 0
      ? `${((good / total) * 100).toFixed(1)}%`
      : "—"
  );
  setText(`${prefix}-health-good`, formatNumber(good));
  setText(`${prefix}-health-slow`, formatNumber(slow));
  setText(`${prefix}-health-unstable`, formatNumber(unstable));
}


/* ============================================================
   SERVICE HEALTH
============================================================ */

function applyHealth(
  prefix,
  service
) {
  const status =
    service?.status ??
    "UNKNOWN";

  const ms =
    service?.ms;

  const color =
    statusColor(
      status
    );

  const statusElement =
    document.getElementById(
      `${prefix}-status`
    );

  const dot =
    document.getElementById(
      `${prefix}-dot`
    );


  if (statusElement) {
    statusElement.textContent =
      status;

    statusElement.style.color =
      color;
  }


  if (dot) {
    dot.style.background =
      color;

    dot.style.boxShadow =
      `0 0 8px ${color}`;
  }


  setText(
    `${prefix}-ms`,

    Number.isFinite(ms)
      ? Math.round(ms)
      : "—"
  );
}


/* ============================================================
   LIVE SAMPLE BARS
============================================================ */

function updateSampleBars(
  samples,
  containerId = "sample-bars"
) {
  const container =
    document.getElementById(
      containerId
    );

  if (!container) {
    return;
  }

  container.innerHTML = "";


  const usable =
    samples.filter(
      sample =>
        Number.isFinite(
          sample?.ms
        )
    );


  if (!usable.length) {
    container.innerHTML = `
      <div class="sample-empty">
        No live probe data
      </div>
    `;

    return;
  }


  const times =
    usable.map(
      sample =>
        sample.ms
    );


  const min =
    Math.min(
      ...times
    );

  const max =
    Math.max(
      ...times
    );

  const range =
    max - min;


  samples.forEach(
    (
      sample,
      index
    ) => {

      const name =
        sample?.name ||
        `Sample ${index + 1}`;

      const ms =
        sample?.ms;

      const valid =
        Number.isFinite(
          ms
        );


      let width = 8;

      let color =
        cssVar(
          "--muted"
        );


      if (valid) {
        const ratio =
          range === 0
            ? 0
            : (
                ms - min
              ) / range;


        const hue =
          120 *
          (
            1 - ratio
          );


        color =
          `hsl(${hue}, 78%, 50%)`;


        width =
          Math.max(
            8,

            (
              ms /
              Math.max(
                max,
                1
              )
            ) * 100
          );
      }


      const row =
        document.createElement(
          "div"
        );

      row.className =
        "sample-row";


      row.innerHTML = `
        <span class="sample-label">
        </span>

        <div class="sample-track">

          <div
            class="sample-fill"
            style="
              width: ${width}%;
              background-color: ${color};
            "
          ></div>

        </div>

        <span class="sample-ms">

          ${
            valid
              ? `${Math.round(ms)} ms`
              : "FAIL"
          }

        </span>
      `;


      row.querySelector(".sample-label").textContent = name;
      container.appendChild(row);
    }
  );
}


/* ============================================================
   HEADER / STALE DATA DETECTION
============================================================ */

function updateFreshness() {
  const stamp = parseTimestamp(lastGoodData?.generated);
  const stale = !stamp || Date.now() - stamp.getTime() > STALE_AFTER_MS;
  const state = refreshFailed ? "error" : stale ? "stale" : "live";
  document.querySelector(".live-badge").dataset.state = state;
  setText("feed-label", { live: "LIVE", stale: "STALE", error: "REFRESH FAILED" }[state]);
  setText("last-update", stamp ? `Updated ${relativeAge(stamp)}` : "Data unavailable");
}

async function loadReports() {
  try {
    const res = await fetch("./reports/index.json", { cache: "no-store" });
    if (!res.ok) throw new Error(`Reports HTTP ${res.status}`);
    const files = await res.json();
    const select = document.getElementById("report-date");
    for (const file of files) {
      if (/^\d{4}\/W\d{2}\/\d{4}-\d{2}-\d{2}\.txt$/.test(file)) {
        select.add(new Option(file.slice(-14, -4), file));
      }
    }
    if (!select.length) return;
    const pick = () => {
      document.getElementById("open-report").href = "./reports/" + select.value;
    };
    select.addEventListener("change", pick);
    pick();
    document.getElementById("report-picker").hidden = false;
  } catch (error) {
    console.warn("Daily reports unavailable", error);
  }
}

/* ============================================================
   UPDATE CHARTS
============================================================ */

function updateCharts(data) {
  if (!visitsChart) return;
  const visits =
    data.visits ?? {};

  const pageLoad =
    data.pageLoad ?? {};

  const r2History =
    data.r2History ?? {};

  const videoHistory =
    data.videoHistory ?? {};

  const audioProbeHealth =
    data.audioProbeHealth ?? {};

  const videoProbeHealth =
    data.videoProbeHealth ?? {};


  visitsChart.data.labels =
    Array.isArray(
      visits.labels
    )
      ? visits.labels
      : [];


  visitsChart
    .data
    .datasets[0]
    .data =
      selectedVisitValues(
        visits
      );


  visitsChart
    .data
    .datasets[0]
    .label =
      excludeBots
        ? "Visits (bots excluded)"
        : "Visits (bots included)";


  visitsChart.update();


  pageLoadChart.data.labels =
    Array.isArray(
      pageLoad.labels
    )
      ? pageLoad.labels
      : [];


  pageLoadChart
    .data
    .datasets[0]
    .data =
      Array.isArray(
        pageLoad.values
      )
        ? pageLoad.values
        : [];


  pageLoadChart.update();


  const r2Labels =
    Array.isArray(
      r2History.labels
    )
      ? r2History.labels
      : [];


  r2Chart.data.labels =
    r2Labels;


  r2Chart
    .data
    .datasets[0]
    .data =
      Array.isArray(
        r2History.average
      )
        ? r2History.average
        : [];


  r2Chart
    .data
    .datasets[1]
    .data =
      Array.isArray(
        r2History.worst
      )
        ? r2History.worst
        : [];


  r2Chart.update();


  const videoLabels =
    Array.isArray(
      videoHistory.labels
    )
      ? videoHistory.labels
      : [];

  videoFetchChart.data.labels =
    videoLabels;

  videoFetchChart
    .data
    .datasets[0]
    .data =
      Array.isArray(
        videoHistory.average
      )
        ? videoHistory.average
        : [];

  videoFetchChart
    .data
    .datasets[1]
    .data =
      Array.isArray(
        videoHistory.worst
      )
        ? videoHistory.worst
        : [];

  videoFetchChart.update();


  updateProbeHealth(
    audioProbeHealthChart,
    audioProbeHealth,
    "audio"
  );

  updateProbeHealth(
    videoProbeHealthChart,
    videoProbeHealth,
    "video"
  );

}


/* ============================================================
   UPDATE NUMBERS
============================================================ */

function updateNumbers(
  data
) {
  const latest =
    data.latest ?? {};

  const analytics =
    latest.analytics ?? {};

  const storageInfo =
    latest.storageInfo ?? {};

  const videoInfo =
    latest.videoInfo ?? {};


  const visitsToday =
    selectedVisitsToday(
      analytics
    );

  /*
   * The panel title says "Average page load — 24h", so its
   * headline value must use the same rolling 24-hour points as
   * the chart below it. Ignore null/missing hours.
   */
  const pageLoad24h =
    averageFinite(
      data.pageLoad?.values
    );

  const pageLoad =
    Number.isFinite(pageLoad24h)
      ? pageLoad24h
      : analytics.pageLoad;

  const storageHealth =
    combinedStorageHealth(
      latest.storage,
      latest.video
    );

  const audioAverage =
    Number.isFinite(
      latest.storage?.audioMs
    )
      ? latest.storage.audioMs
      : latest.storage?.ms;

  const videoFetch =
    latest.video?.ms;

  setText(
    "visits-today",

    formatNumber(
      visitsToday
    )
  );


  setText(
    "page-load-now",

    Number.isFinite(
      pageLoad
    )
      ? Math.round(
          pageLoad
        )
      : "—"
  );


  setText(
    "audio-response-now",

    Number.isFinite(audioAverage)
      ? Math.round(audioAverage)
      : "—"
  );


  setText(
    "video-fetch-now",

    Number.isFinite(videoFetch)
      ? Math.round(videoFetch)
      : "—"
  );


  setText(
    "stored-data",

    Number.isFinite(
      storageInfo.gb
    )
      ? `${storageInfo.gb.toFixed(2)} GB`
      : "—"
  );


  setText(
    "object-count",

    formatNumber(
      storageInfo.objects
    )
  );


  setText(
    "video-stored-data",

    Number.isFinite(
      videoInfo.gb
    )
      ? `${videoInfo.gb.toFixed(2)} GB`
      : "—"
  );


  setText(
    "video-object-count",

    formatNumber(
      videoInfo.objects
    )
  );


  setText(
    "summary-visits",

    formatNumber(
      visitsToday
    )
  );


  setText(
    "summary-page-load",

    formatMs(
      pageLoad
    )
  );


  setText(
    "summary-r2",

    formatMs(
      storageHealth.ms
    )
  );


  applyHealth(
    "frontend",
    latest.frontend
  );


  applyHealth(
    "database",
    latest.database
  );


  applyHealth(
    "storage",
    storageHealth
  );
}


/* ============================================================
   APPLY COMPLETE DASHBOARD PAYLOAD
============================================================ */

function applyDashboard(
  data
) {
  lastGoodData = data;
  refreshFailed = false;
  const note = document.getElementById("analytics-note");
  const analytics = data.latest.analytics;
  const noTiming = !Number.isFinite(averageFinite(data.pageLoad?.values));
  note.textContent = data.sourceFallback?.analytics
    ? "Showing recent Cloudflare analytics while the feed catches up."
    : !Number.isFinite(analytics?.visits)
      ? "Cloudflare visit data is unavailable. Service checks refresh independently."
      : noTiming ? "No Cloudflare page-load samples in the last 24 hours." : "";
  note.hidden = !note.textContent;


  updateNumbers(
    data
  );


  updateCharts(
    data
  );


  updateSampleBars(
    Array.isArray(
      data.samples
    )
      ? data.samples
      : []
  );


  updateSampleBars(
    Array.isArray(
      data.videoSamples
    )
      ? data.videoSamples
      : [],

    "video-sample-bars"
  );


  updateFreshness();
  document.dispatchEvent(new Event("monitor:updated"));
}


/* ============================================================
   FETCH R2 DASHBOARD JSON
============================================================ */

async function readFeed(file) {
  const response = await fetch(`${FEED_BASE}${file}?t=${Date.now()}`, {
    cache: "no-store", credentials: "omit", signal: AbortSignal.timeout(15000)
  });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

async function fetchDashboard() {
  try {
    const data = await readFeed("dashboard.json");
    if (!data?.latest?.frontend || !parseTimestamp(data.generated)) {
      throw new Error("Missing health data");
    }
    applyDashboard(data);
  } catch (error) {
    console.error("W41IT dashboard refresh failed", error);
    refreshFailed = true;
    updateFreshness();
  }
}

function init() {
  loadReports();
  if (typeof Chart === "function") {
    buildVisitsChart();
    buildPageLoadChart();
    buildR2Chart();
    buildVideoChart();
    audioProbeHealthChart = buildProbeHealthChart("audio-health-chart");
    videoProbeHealthChart = buildProbeHealthChart("video-health-chart");
  } else {
    document.getElementById("charts-note").hidden = false;
  }

  const botFilterToggle =
    document.getElementById(
      "bot-filter-toggle"
    );

  botFilterToggle?.addEventListener(
    "click",
    () => {
      excludeBots =
        !excludeBots;

      updateBotFilterControl();

      if (lastGoodData) {
        updateNumbers(
          lastGoodData
        );

        updateCharts(
          lastGoodData
        );
      }
    }
  );

  updateBotFilterControl();

  fetchDashboard();

  setInterval(
    fetchDashboard,
    REFRESH_MS
  );

  setInterval(
    () => {
      if (lastGoodData) {
        updateFreshness();
      }
    },

    15_000
  );
}


init();
