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
  const dark = document.body.dataset.page === "analytics";
  const axisColor = dark ? "#8796ad" : "#676775";
  const labels = data.map((row) => row[0]);
  const numbers = data.map((row) => row[1]);
  const labelWidth = Math.min(smallScreen.matches ? 86 : 118, 8 + Math.max(...labels.map((name) => [...name].length)) * 12);
  const label = {
    color: axisColor, fontSize: 11, overflow: "truncate", width: vertical ? 70 : labelWidth,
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
      color: axisColor, fontSize: 11,
      formatter: (number) => isEvaluation ? number.toFixed(1) : compact.format(number),
    },
    splitLine: { lineStyle: { color: dark ? "rgba(185, 205, 233, .09)" : "#e9e7f0" } },
  };
  const tooltip = {
    backgroundColor: dark ? "rgba(10, 16, 30, .96)" : "rgba(30, 27, 43, .94)",
    borderColor: dark ? "rgba(175, 207, 235, .2)" : "transparent",
    borderWidth: dark ? 1 : 0,
    padding: [9, 12],
    textStyle: { color: dark ? "#eef2f8" : "#fff", fontSize: 12 },
    extraCssText: `border-radius:10px;box-shadow:0 10px 30px ${dark ? "rgba(0,0,0,.35)" : "rgba(25,23,34,.16)"};`,
  };
  const chart = window.echarts.init(element, null, { renderer: "canvas" });
  if (key === "stars") {
    const total = numbers.reduce((sum, n) => sum + n, 0);
    chart.setOption({
      animation: !reduceMotion.matches, animationDuration: 650, animationEasing: "cubicOut",
      color: dark ? ["#a47f91", "#b49b83", "#b8ae8a", "#8bb3b8", "#778bb8"] : ["#d66a83", "#e5a044", "#b3a34f", "#56ac94", "#7564d9"],
      title: { text: String(total), subtext: "条评分", left: "center", top: "30%", textAlign: "center",
        textStyle: { fontSize: 25, color: dark ? "#e8eef6" : "#292536" }, subtextStyle: { color: axisColor } },
      legend: { bottom: 2, itemWidth: 9, itemHeight: 9, icon: "circle", itemGap: 9, textStyle: { color: axisColor } },
      tooltip: { ...tooltip, trigger: "item", renderMode: "richText", confine: true, formatter: "{b} · {c} 条（{d}%）" },
      series: [{ type: "pie", radius: ["49%", "70%"], center: ["50%", "41%"],
        label: { show: false }, itemStyle: { borderWidth: 3, borderColor: dark ? "#101829" : "#fff", borderRadius: 5 },
        data: labels.map((name, index) => ({ name, value: numbers[index] })) }],
    });
    chartMap.set(element, chart);
    return;
  }
  const barColor = dark
    ? new window.echarts.graphic.LinearGradient(0, 0, vertical ? 0 : 1, vertical ? 1 : 0, [
      { offset: 0, color: vertical ? "#6f8fb9" : "#6583ad" },
      { offset: 1, color: vertical ? "#b9dce5" : "#badfe6" },
    ])
    : "#7564d9";
  chart.setOption({
    color: [barColor],
    animation: !reduceMotion.matches,
    animationDuration: 650,
    animationEasing: "cubicOut",
    textStyle: { fontFamily: getComputedStyle(document.body).fontFamily },
    tooltip: {
      ...tooltip,
      trigger: "axis", renderMode: "richText", confine: true,
      axisPointer: { type: "shadow", shadowStyle: { color: dark ? "rgba(151, 190, 226, .075)" : "rgba(103,87,217,.055)" } },
    },
    grid: { left: vertical ? 35 : labelWidth + 11, right: 22, top: 15, bottom: 29 },
    xAxis: vertical ? category : value,
    yAxis: vertical ? value : category,
    series: [{
      type: "bar",
      data: numbers,
      barMaxWidth: vertical ? 34 : 17,
      itemStyle: { color: barColor, borderRadius: vertical ? [6, 6, 2, 2] : [2, 6, 6, 2] },
      emphasis: { itemStyle: { color: dark ? "#d8e7f4" : "#5342c2" } },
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
