// "Avtomatik xulosa": a DETERMINISTIC template over facts the API returned. It is not AI (the LLM
// is Stage 11) and it never states a fact that is not in the payload. All prose is in strings.ts.

import type { IncidentAlert, IncidentDetail } from "../api/types";
import { s } from "../strings";
import { age, clockHM, duration, labelled, metricValue, sigma } from "./format";

export interface Summary { sentences: string[]; source: string }

const detectorName = (d: string): string => s.explain.detector[d] ?? d;

/** observed vs expected, sigma, detector, since when — only from fields that exist.
 *  Expected/σ describe the CURRENT baseline (API `signal`), so they are used only while the
 *  incident is open; a resolved incident is described with alert-time facts only. */
export function buildSummary(d: IncidentDetail, nowMs: number): Summary {
  const { incident, alerts, signal } = d;
  const open = incident.status !== "resolved";
  const first: IncidentAlert | undefined = alerts[0];
  const sentences: string[] = [];
  const detectors = [...new Set(alerts.map((a) => detectorName(a.detector)))];

  if (signal) {
    const shown = open && signal.current !== undefined ? signal.current : signal.observed;
    // "now" only when the API sent a current reading; otherwise the value IS the alert-time one.
    const when = open && signal.current !== undefined ? s.explain.nowWord : s.explain.atAlertWord;
    const who = first ? detectorName(first.detector) : s.explain.fallbackRule;
    let line = s.explain.reading(incident.hostname, labelled(signal.metric, signal.label).toLowerCase(), when, metricValue(signal.metric, shown));
    if (open && signal.expected !== undefined && signal.deviation_sigma !== undefined) {
      line += s.explain.vsExpected(who, metricValue(signal.metric, signal.expected), sigma(signal.deviation_sigma));
    } else if (signal.threshold != null) {
      line += s.explain.vsThreshold(who, metricValue(signal.metric, signal.threshold));
    }
    sentences.push(`${line}.`);
  } else {
    sentences.push(s.explain.noSignal(incident.hostname, incident.title));
  }

  if (open) {
    sentences.push(s.explain.openSince(age(incident.detected_at, nowMs), clockHM(incident.detected_at)));
  } else if (incident.resolved_at) {
    const secs = (Date.parse(incident.resolved_at) - Date.parse(incident.detected_at)) / 1000;
    sentences.push(s.explain.resolvedAfter(clockHM(incident.detected_at), duration(secs)));
  }

  // A merged incident can be about more than the first alert (e.g. opened by mem_drift, now cpu_high
  // firing and awaiting a decision): name what is firing NOW, each with its own reading and threshold.
  const firingNow = alerts
    .filter((a) => a.state === "firing" && a.id !== first?.id && a.observed_value != null)
    .sort((a, b) => Date.parse(b.started_at) - Date.parse(a.started_at))
    .slice(0, 2);
  if (open && firingNow.length) {
    sentences.push(s.explain.firingNow(firingNow.map((a) =>
      s.explain.firingItem(a.rule_key, labelled(a.metric, a.label), metricValue(a.metric, a.observed_value),
        a.threshold_value != null ? metricValue(a.metric, a.threshold_value) : null))));
  }

  if (alerts.length > 1) sentences.push(s.explain.merged(alerts.length, detectors.join(", ")));
  else if (alerts.length === 1) sentences.push(s.explain.detectedBy(detectors[0] ?? ""));

  const source = alerts.length ? alerts.map((a) => `${a.rule_key} (${detectorName(a.detector)})`).join(", ") : s.none;
  return { sentences, source };
}

export interface Fact { label: string; value: string; warn?: boolean }

/** The three header facts of the incident page (same rule as above: live baseline only while open). */
export function headerFacts(d: IncidentDetail): Fact[] {
  const sig = d.signal;
  const f = s.incident;
  if (!sig) return [{ label: f.observed, value: s.none }, { label: f.expected, value: s.none }, { label: f.deviation, value: s.none }];
  const open = d.incident.status !== "resolved";
  if (open && sig.current !== undefined && sig.expected !== undefined && sig.deviation_sigma !== undefined) {
    return [
      { label: f.observed, value: metricValue(sig.metric, sig.current), warn: true },
      { label: f.expected, value: metricValue(sig.metric, sig.expected) },
      { label: f.deviation, value: sigma(sig.deviation_sigma) },
    ];
  }
  const end = d.incident.resolved_at ? Date.parse(d.incident.resolved_at) : null;
  return [
    open && sig.current !== undefined
      ? { label: f.observed, value: metricValue(sig.metric, sig.current), warn: true }
      : { label: f.observedAtAlert, value: metricValue(sig.metric, sig.observed), warn: open },
    { label: f.threshold, value: metricValue(sig.metric, sig.threshold) },
    end !== null
      ? { label: f.lasted, value: duration((end - Date.parse(d.incident.detected_at)) / 1000) }
      : { label: f.deviation, value: s.none },
  ];
}
