"use strict";

const compact = new Intl.NumberFormat("zh-CN", { notation: "compact", maximumFractionDigits: 1 });
const chartMap = new Map();
const smallScreen = window.matchMedia("(max-width: 620px)");
const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

function drawChart(element) {
  const key = element.dataset.chart;
  const data = JSON.parse(document.getElementById("data-" + key).textContent);
  const vertical = key === "sizes" || key === "stars";
  const isEvaluation = key === "evaluation";
  const labels = data.map((row) => row[0]);
  const numbers = data.map((row) => row[1]);
  const labelWidth = Math.min(smallScreen.matches ? 86 : 118, 8 + Math.max(...labels.map((name) => [...name].length)) * 12);
  const label = {
    color: "#566174", fontSize: 11, overflow: "truncate", width: vertical ? 70 : labelWidth,
  };
  const category = {
    type: "category", data: labels, axisLabel: label, inverse: !vertical,
    axisTick: { show: false }, axisLine: { show: false },
  };
  const value = {
    type: "value",
    min: 0,
    max: isEvaluation ? 1 : undefined,
    minInterval: isEvaluation ? 0 : 1,
    splitNumber: 4,
    axisLabel: {
      color: "#566174", fontSize: 11,
      formatter: (number) => isEvaluation ? number.toFixed(1) : compact.format(number),
    },
    splitLine: { lineStyle: { color: "#e8edf4" } },
  };
  const chart = window.echarts.init(element, null, { renderer: "canvas" });
  if (key === "stars") {
    const total = numbers.reduce((sum, n) => sum + n, 0);
    chart.setOption({
      animation: !reduceMotion.matches, animationDuration: 240,
      color: ["#b53948", "#d37d33", "#a89541", "#29938c", "#3869d8"],
      title: { text: String(total), subtext: "条评分", left: "center", top: "30%", textAlign: "center",
        textStyle: { fontSize: 24, color: "#203046" }, subtextStyle: { color: "#566174" } },
      legend: { bottom: 2, itemWidth: 10, itemHeight: 10, icon: "circle", itemGap: 9 },
      tooltip: { trigger: "item", renderMode: "richText", confine: true, formatter: "{b} · {c} 条（{d}%）" },
      series: [{ type: "pie", radius: ["49%", "70%"], center: ["50%", "41%"],
        label: { show: false }, itemStyle: { borderWidth: 2, borderColor: "#fff" },
        data: labels.map((name, index) => ({ name, value: numbers[index] })) }],
    });
    chartMap.set(element, chart);
    return;
  }
  chart.setOption({
    color: ["#3869d8"],
    animation: !reduceMotion.matches,
    animationDuration: 240,
    textStyle: { fontFamily: getComputedStyle(document.body).fontFamily },
    tooltip: {
      trigger: "axis", renderMode: "richText", confine: true,
      axisPointer: { type: "shadow" },
    },
    grid: { left: vertical ? 35 : labelWidth + 11, right: 22, top: 12, bottom: 29 },
    xAxis: vertical ? category : value,
    yAxis: vertical ? value : category,
    series: [{
      type: "bar",
      data: numbers,
      barMaxWidth: vertical ? 34 : 17,
      itemStyle: { borderRadius: vertical ? [5, 5, 0, 0] : [0, 5, 5, 0] },
    }],
  });
  chartMap.set(element, chart);
}

const boxes = document.querySelectorAll("[data-chart]");
if (window.echarts && boxes.length) {
  const resize = new ResizeObserver((entries) => {
    for (const entry of entries) chartMap.get(entry.target)?.resize();
  });
  const visible = new IntersectionObserver((entries) => {
    for (const { target, isIntersecting } of entries) {
      if (!isIntersecting) continue;
      drawChart(target);
      resize.observe(target);
      visible.unobserve(target);
    }
  }, { rootMargin: "160px" });
  for (const box of boxes) visible.observe(box);
}
