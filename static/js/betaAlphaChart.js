/*
 * Interactive 12M Beta vs. Annualised Alpha scatter chart with 1M-ago trajectory.
 *
 * Uses SVG DOM nodes (no innerHTML) so it satisfies test_static_assets.py.
 */

import { el, heading } from "./dom.js";
import * as f from "./fmt.js";

const SVG_NS = "http://www.w3.org/2000/svg";

function svgEl(tag, attrs = {}, text = null) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== null && v !== undefined) node.setAttribute(k, String(v));
  }
  if (text !== null && text !== undefined) node.textContent = String(text);
  return node;
}

const KIND_STYLE = {
  portfolio: { color: "#eab308", label: "Portfolio Avg" },
  holding: { color: "#0284c7", label: "Holding" },
  watch: { color: "#9333ea", label: "Watchlist" },
  compare: { color: "#16a34a", label: "Compared" },
};

/**
 * Render an interactive Beta vs. Alpha scatter chart.
 *
 * @param {object} opts
 * @param {string} opts.title
 * @param {string} [opts.subtitle]
 * @param {string} [opts.benchmark]
 * @param {Array<object>} opts.items
 * @param {boolean} [opts.allowHide]
 * @param {Set<string>} [opts.hiddenKeys]
 */
export function betaAlphaChart({
  title,
  subtitle = null,
  benchmark = "MSCI ACWI",
  items = [],
  allowHide = false,
  hiddenKeys = new Set(),
}) {
  const allValid = items.filter(
    (d) => d.beta !== null && d.beta !== undefined && d.alpha !== null && d.alpha !== undefined,
  );
  const section = el("section", {
    style: "margin: 2.25rem auto 0; max-width: 1260px; width: 100%; text-align: center;",
  });
  section.append(heading(title));
  if (subtitle) section.append(el("p.sub", { style: "margin: 0.25rem auto 0.85rem;", text: subtitle }));

  if (!allValid.length) {
    section.append(el("p.muted", { text: "Not enough 12-month price history to plot Beta vs. Alpha." }));
    return section;
  }

  let showPrev = false;
  const checkbox = el("input", { type: "checkbox" });
  const toggleLabel = el(
    "label",
    {
      style:
        "display: inline-flex; align-items: center; gap: 0.45rem; cursor: pointer; font-size: 0.9rem;",
    },
    checkbox,
    el("span", { text: "Compare vs. 1M ago (show dotted trajectory)" }),
  );

  const controlsBar = el(
    "div",
    {
      style:
        "display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 0.75rem; margin-bottom: 0.7rem;",
    },
    toggleLabel,
  );

  const chipBar = el("div.chips", {
    style: "justify-content: center; margin-bottom: 0.75rem;",
  });

  const wrap = el("div", {
    style: "position: relative; width: 100%; max-width: 1260px; margin: 0 auto; text-align: left;",
  });
  const tooltip = el("div", {
    style:
      "position: absolute; display: none; pointer-events: none; z-index: 20; " +
      "background: var(--card, #1e293b); color: var(--fg, #f8fafc); " +
      "border: 1px solid var(--border, #334155); border-radius: 8px; " +
      "padding: 0.6rem 0.75rem; font-size: 0.8rem; line-height: 1.4; " +
      "box-shadow: 0 8px 24px rgba(0,0,0,0.28); min-width: 230px; max-width: 300px;",
  });

  const svgHost = el("div");
  wrap.append(svgHost, tooltip);
  section.append(controlsBar);
  if (allowHide) section.append(chipBar);
  section.append(wrap);

  const showTip = (ev, d) => {
    const lines = [
      el("div", { style: "font-weight: 700; margin-bottom: 0.2rem;", text: `${d.label} · ${d.name || ""}` }),
      el("div", {
        text: `Beta: ${f.beta(d.beta)}   |   Alpha: ${f.pct(d.alpha, { sign: true })}   |   R²: ${d.r2 != null ? Math.round(d.r2 * 100) + "%" : "—"}`,
      }),
    ];
    if (showPrev && d.betaPrev != null && d.alphaPrev != null) {
      lines.push(
        el("div", {
          style: "opacity: 0.85; font-size: 0.75rem;",
          text: `1M ago: β ${f.beta(d.betaPrev)} · α ${f.pct(d.alphaPrev, { sign: true })}`,
        }),
      );
    }
    const rets = [
      ["1M", d.ret1m],
      ["3M", d.ret3m],
      ["6M", d.ret6m],
      ["12M", d.ret1y],
    ]
      .filter(([, v]) => v !== null && v !== undefined)
      .map(([k, v]) => `${k}: ${f.pct(v, { sign: true })}`);
    if (rets.length) {
      lines.push(
        el("div", {
          style: "margin-top: 0.25rem; padding-top: 0.25rem; border-top: 1px solid rgba(148,163,184,0.25); font-size: 0.76rem;",
          text: rets.join("  ·  "),
        }),
      );
    }
    tooltip.replaceChildren(...lines);
    tooltip.style.display = "block";

    const rect = wrap.getBoundingClientRect();
    const xPos = ev.clientX - rect.left + 14;
    const yPos = ev.clientY - rect.top - 12;
    tooltip.style.left = `${Math.min(xPos, Math.max(10, rect.width - 290))}px`;
    tooltip.style.top = `${Math.max(6, yPos)}px`;
  };

  const hideTip = () => {
    tooltip.style.display = "none";
  };

  const renderSvg = () => {
    const valid = allValid.filter((d) => !hiddenKeys.has(d.key));

    if (allowHide) {
      const chips = allValid
        .filter((d) => d.kind !== "portfolio" && !hiddenKeys.has(d.key))
        .map((d) =>
          el(
            "span.chip",
            el("span", { text: d.label }),
            el("button.linklike", {
              type: "button",
              text: "×",
              title: `Hide ${d.label} from this Beta vs. Alpha chart.`,
              onclick: () => {
                hiddenKeys.add(d.key);
                renderSvg();
              },
            }),
          ),
        );
      const hiddenCount = allValid.filter((d) => d.kind !== "portfolio" && hiddenKeys.has(d.key)).length;
      if (hiddenCount > 0) {
        chips.push(
          el("button.small", {
            type: "button",
            text: `Restore ${hiddenCount} hidden`,
            onclick: () => {
              hiddenKeys.clear();
              renderSvg();
            },
          }),
        );
      }
      chipBar.replaceChildren(...chips);
    }

    if (!valid.length) {
      svgHost.replaceChildren(el("p.muted", { style: "text-align: center;", text: "All tickers hidden." }));
      return;
    }

    const W = 1160;
    const H = 660;
    const ML = 72;
    const MR = 34;
    const MT = 38;
    const MB = 54;
    const PW = W - ML - MR;
    const PH = H - MT - MB;

    const allX = [0, 1];
    const allY = [0];
    for (const d of valid) {
      allX.push(Number(d.beta));
      allY.push(Number(d.alpha) * 100);
      if (showPrev && d.betaPrev != null && d.alphaPrev != null) {
        allX.push(Number(d.betaPrev));
        allY.push(Number(d.alphaPrev) * 100);
      }
    }
    const xMin = Math.min(...allX) - 0.2;
    const xMax = Math.max(...allX) + 0.25;
    const yMin = Math.min(...allY) - 6;
    const yMax = Math.max(...allY) + 8;

    const sx = (b) => ML + ((b - xMin) / (xMax - xMin)) * PW;
    const sy = (aPct) => MT + (1 - (aPct - yMin) / (yMax - yMin)) * PH;

    const svg = svgEl("svg", {
      viewBox: `0 0 ${W} ${H}`,
      style:
        "width: 100%; height: auto; display: block; margin: 0 auto; border-radius: 8px; " +
        "background: rgba(15, 23, 42, 0.04); border: 1px solid var(--border, rgba(148,163,184,0.25));",
    });

    // Sweet-spot quadrant: beta < 1.0, alpha > 0%
    const xSweetRight = Math.min(sx(1.0), ML + PW);
    const ySweetBottom = Math.min(sy(0), MT + PH);
    if (xSweetRight > ML && ySweetBottom > MT) {
      svg.append(
        svgEl("rect", {
          x: ML,
          y: MT,
          width: xSweetRight - ML,
          height: ySweetBottom - MT,
          fill: "#16a34a",
          "fill-opacity": "0.07",
        }),
        svgEl(
          "text",
          { x: ML + 12, y: MT + 20, fill: "#16a34a", "font-size": "12", "font-weight": "600" },
          "Defensive Outperformers (β < 1, α > 0%)",
        ),
      );
    }

    // X grid
    const xStep = xMax - xMin > 2.5 ? 0.5 : 0.25;
    const xStart = Math.ceil(xMin / xStep) * xStep;
    for (let xv = xStart; xv <= xMax + 1e-6; xv += xStep) {
      const x = sx(xv);
      const isRef = Math.abs(xv - 1.0) < 1e-4;
      svg.append(
        svgEl("line", {
          x1: x,
          y1: MT,
          x2: x,
          y2: MT + PH,
          stroke: isRef ? "#64748b" : "rgba(148,163,184,0.22)",
          "stroke-dasharray": isRef ? "5,4" : null,
          "stroke-width": 1,
        }),
        svgEl(
          "text",
          { x, y: MT + PH + 18, fill: "currentColor", "font-size": "11.5", "text-anchor": "middle", opacity: "0.75" },
          xv.toFixed(2).replace(/\.00$/, ".0"),
        ),
      );
    }

    // Y grid
    const ySpan = yMax - yMin;
    const yStep = ySpan > 80 ? 20 : ySpan > 40 ? 10 : 5;
    const yStart = Math.ceil(yMin / yStep) * yStep;
    for (let yv = yStart; yv <= yMax + 1e-6; yv += yStep) {
      const y = sy(yv);
      const isRef = Math.abs(yv) < 1e-4;
      svg.append(
        svgEl("line", {
          x1: ML,
          y1: y,
          x2: ML + PW,
          y2: y,
          stroke: isRef ? "#64748b" : "rgba(148,163,184,0.22)",
          "stroke-dasharray": isRef ? "5,4" : null,
          "stroke-width": 1,
        }),
        svgEl(
          "text",
          { x: ML - 8, y: y + 4, fill: "currentColor", "font-size": "11.5", "text-anchor": "end", opacity: "0.75" },
          `${yv > 0 ? "+" : ""}${Math.round(yv)}%`,
        ),
      );
    }

    // Axis titles
    svg.append(
      svgEl(
        "text",
        { x: ML + PW / 2, y: H - 12, fill: "currentColor", "font-size": "13", "text-anchor": "middle", opacity: "0.85" },
        `12M Weekly Beta (vs ${benchmark}) · Marker size = 12M Return`,
      ),
      svgEl(
        "text",
        {
          x: 18,
          y: MT + PH / 2,
          fill: "currentColor",
          "font-size": "13",
          "text-anchor": "middle",
          opacity: "0.85",
          transform: `rotate(-90 18 ${MT + PH / 2})`,
        },
        "12M Annualised Alpha (%)",
      ),
    );

    // 1M ago dotted trajectories
    if (showPrev) {
      for (const d of valid) {
        if (d.betaPrev == null || d.alphaPrev == null) continue;
        const st = KIND_STYLE[d.kind] || KIND_STYLE.holding;
        const x0 = sx(Number(d.betaPrev));
        const y0 = sy(Number(d.alphaPrev) * 100);
        const x1 = sx(Number(d.beta));
        const y1 = sy(Number(d.alpha) * 100);
        svg.append(
          svgEl("line", {
            x1: x0,
            y1: y0,
            x2: x1,
            y2: y1,
            stroke: st.color,
            "stroke-width": 1.6,
            "stroke-dasharray": "4,3",
            "stroke-opacity": "0.65",
          }),
          svgEl("circle", {
            cx: x0,
            cy: y0,
            r: 4.5,
            fill: st.color,
            "fill-opacity": "0.35",
            stroke: st.color,
            "stroke-width": 1,
          }),
        );
      }
    }

    // Current points + labels + hit targets (size based on 12M return)
    for (const d of valid) {
      const st = KIND_STYLE[d.kind] || KIND_STYLE.holding;
      const x = sx(Number(d.beta));
      const y = sy(Number(d.alpha) * 100);
      const ret1yVal = d.ret1y != null ? Number(d.ret1y) : 0;
      const r =
        d.kind === "portfolio"
          ? 9
          : Math.max(5.5, Math.min(17, 5.5 + Math.max(0, ret1yVal) * 24));

      if (d.kind === "watch") {
        svg.append(
          svgEl("polygon", {
            points: `${x},${y - r} ${x + r},${y} ${x},${y + r} ${x - r},${y}`,
            fill: st.color,
            "fill-opacity": "0.85",
            stroke: "#ffffff",
            "stroke-width": 1.2,
          }),
        );
      } else if (d.kind === "compare") {
        svg.append(
          svgEl("polygon", {
            points: `${x},${y - r} ${x + r},${y + r} ${x - r},${y + r}`,
            fill: st.color,
            "fill-opacity": "0.85",
            stroke: "#ffffff",
            "stroke-width": 1.2,
          }),
        );
      } else {
        svg.append(
          svgEl("circle", {
            cx: x,
            cy: y,
            r,
            fill: st.color,
            "fill-opacity": "0.85",
            stroke: "#ffffff",
            "stroke-width": 1.3,
          }),
        );
      }

      svg.append(
        svgEl(
          "text",
          {
            x: x + r + 5,
            y: y + 4,
            fill: st.color,
            "font-size": "11.5",
            "font-weight": "600",
          },
          d.label,
        ),
      );

      const hit = svgEl("circle", {
        cx: x,
        cy: y,
        r: Math.max(13, r + 4),
        fill: "transparent",
        style: "cursor: pointer;",
      });
      hit.addEventListener("pointerenter", (ev) => showTip(ev, d));
      hit.addEventListener("pointermove", (ev) => showTip(ev, d));
      hit.addEventListener("pointerleave", hideTip);
      svg.append(hit);
    }

    // Compact legend (top-right)
    const presentKinds = [...new Set(valid.map((d) => d.kind))];
    let lx = ML + PW - 12;
    for (const k of presentKinds.reverse()) {
      const st = KIND_STYLE[k] || KIND_STYLE.holding;
      svg.append(
        svgEl(
          "text",
          { x: lx, y: MT + 16, fill: st.color, "font-size": "12", "font-weight": "600", "text-anchor": "end" },
          `● ${st.label}`,
        ),
      );
      lx -= 115;
    }

    svgHost.replaceChildren(svg);
  };

  checkbox.addEventListener("change", () => {
    showPrev = checkbox.checked;
    renderSvg();
  });

  renderSvg();
  return section;
}
