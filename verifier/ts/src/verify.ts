// Judge a Cold-witness log: docs/FORMAT.md section 10. A port of
// verifier/coldwitness/verify.py; the two must agree on every test vector
// in vectors/. Where this file and FORMAT.md disagree, this file is wrong.
//
// `verifyLog` checks integrity (10.1) and, only if that passes, judges the
// trip (10.2 to 10.4). `verifyLink` checks an NFC link (section 7).
// MIT licence, part of Cold-witness.

import {
  ARRIVE,
  BOOT,
  CELL,
  DEV_FAIL,
  DEV_NOT_ARMED,
  DEV_PASS_SO_FAR,
  DROP,
  FLAGS_KNOWN,
  FORMAT_VERSION,
  FULL,
  FormatError,
  KIND_READOUT,
  KIND_TAP,
  NO_LIMIT,
  NO_TEMP,
  READING,
  RESET_NAMES,
  SIG_LEN,
  Record,
  Seal,
  Statement,
  TAP,
  TYPE_NAMES,
  bytesEqual,
  hex,
  keyIdOf,
  parseLink,
  parseLogFile,
  parseRecord,
  parseSeal,
  parseStatement,
  recCause,
  recFfSrc,
  recMillivolts,
  recPhoneMs,
  recStatus,
  recTemp,
  reservedOk,
  sha256,
} from './fmt';

export type Verdict = 'PASS' | 'FAIL' | 'INCOMPLETE' | 'INVALID';

export const NOMINAL_K = 0.001; // ms of real time per µs of device time
export const MKT_DH_R = 10000.0; // ΔH/R in kelvin

// ---------------------------------------------------------------------------
// Signatures

/** The WebCrypto in this browser or Node. */
function subtle(): SubtleCrypto {
  const c = (globalThis as { crypto?: Crypto }).crypto;
  if (!c || !c.subtle) {
    throw new Error('WebCrypto is not available (the page must be served over HTTPS)');
  }
  return c.subtle;
}

/** A plain ArrayBuffer copy, which every TypeScript lib accepts as BufferSource. */
function buf(b: Uint8Array): ArrayBuffer {
  return b.slice().buffer as ArrayBuffer;
}

/** ECDSA P-256 over SHA-256(message), signature raw r || s. */
export async function checkSignature(
  pubkey: Uint8Array,
  message: Uint8Array,
  sig: Uint8Array,
): Promise<boolean> {
  if (sig.length !== SIG_LEN) return false;
  let key: CryptoKey;
  try {
    key = await subtle().importKey(
      'raw',
      buf(pubkey),
      { name: 'ECDSA', namedCurve: 'P-256' },
      false,
      ['verify'],
    );
  } catch {
    return false; // not a point on the curve
  }
  try {
    return await subtle().verify({ name: 'ECDSA', hash: 'SHA-256' }, key, buf(sig), buf(message));
  } catch {
    return false;
  }
}

/** Section 5. Returns [h0, hN]. */
export function chain(seal: Uint8Array, records: Uint8Array[]): [Uint8Array, Uint8Array] {
  const h0 = sha256(seal);
  let h = h0;
  const buf = new Uint8Array(48);
  for (const r of records) {
    buf.set(h, 0);
    buf.set(r, 32);
    h = sha256(buf);
  }
  return [h0, h];
}

// ---------------------------------------------------------------------------
// The judged trip

export interface Excursion {
  first_seq: number;
  last_seq: number;
  start_ms: number | null; // real time of the first reading
  end_ms: number | null; // real time of the last reading plus its coverage
  duration_s: number;
  peak: number; // reading furthest outside the band, 0.01 °C
  counted: boolean;
}

/** A stretch of time: no data, or the unknown gap at a time break. */
export interface Span {
  seg: number;
  start_t: number;
  end_t: number | null;
  start_ms: number | null;
  end_ms: number | null;
  duration_s: number | null;
}

/** One READING, for the report and the chart. */
export interface Row {
  seq: number;
  seg: number;
  t: number;
  real_ms: number | null;
  temp: number | null; // null when status is not 0
  status: number;
  armed: boolean;
  judged: boolean;
  out: boolean;
  coverage_s: number;
}

export interface Event {
  seq: number;
  type: string;
  seg: number;
  t: number;
  real_ms: number | null;
  detail: string;
  judged: boolean;
}

export interface Judgement {
  verdict: 'PASS' | 'FAIL' | 'INCOMPLETE';
  fail_reasons: string[];
  incomplete_reasons: string[];
  anchored: boolean; // an ARRIVE anchor corrects the clock
  k: number; // ms per µs for segment 0
  rate_error_ppm: number | null;
  arrive_seq: number | null;
  span_end_seq: number | null;
  time_breaks: number[]; // seq of the first record after each break
  armed: boolean;
  armed_seq: number | null; // first record at or after arming
  armed_ms: number | null;
  excursions: Excursion[];
  out_s: number; // counted excursions only
  longest: Excursion | null; // longest counted excursion
  peak: { temp: number; seq: number; real_ms: number | null } | null;
  t_min: number | null;
  t_max: number | null;
  t_avg: number | null; // 0.01 °C
  mkt: number | null; // °C
  n_judged_readings: number;
  nodata: Span[];
  nodata_s: number;
  rows: Row[];
  events: Event[];
  after_span: number; // records after the judged span
}

function out(seal: Seal, temp: number): boolean {
  return temp < seal.band_low || temp > seal.band_high;
}

/** How far outside the band, 0.01 °C; 0 inside. */
function beyond(seal: Seal, temp: number): number {
  return Math.max(seal.band_low - temp, temp - seal.band_high, 0);
}

/** Section 10.4. Temperatures in °C, result in °C. */
export function meanKinetic(tempsC: number[]): number {
  let s = 0;
  for (const t of tempsC) s += Math.exp(-MKT_DH_R / (t + 273.15));
  return MKT_DH_R / -Math.log(s / tempsC.length) - 273.15;
}

/** Python's "{x:.1f}" for the reason strings. */
function f1(x: number): string {
  return x.toFixed(1);
}

/**
 * Sections 10.2 and 10.3 on records already known to be intact.
 * nominal=true ignores the arrival anchor's rate (k = 0.001), which is how
 * the device itself counts.
 */
export function judge(seal: Seal, recs: Record[], nominal = false): Judgement {
  const P = seal.period_s * 1_000_000;
  const P2 = 2 * P;
  const T0 = seal.seal_t;
  const U0 = seal.seal_phone_ms;

  // Time breaks: device time going backwards (10.2), over all records.
  const segOf: number[] = [];
  const breaksAll: [number, number][] = []; // [index, seq]
  let s = 0;
  let prev = T0;
  recs.forEach((r, i) => {
    if (r.t < prev) {
      s += 1;
      breaksAll.push([i, r.seq]);
    }
    segOf.push(s);
    prev = r.t;
  });

  // The judged span ends at the last ARRIVE (10.3 step 6).
  let arriveI: number | null = null;
  recs.forEach((r, i) => {
    if (r.type === ARRIVE) arriveI = i;
  });
  const endI = arriveI !== null ? arriveI : recs.length - 1;
  const span = recs.slice(0, endI + 1);
  const lastSeg = endI >= 0 ? segOf[endI] : 0;
  const timeBreaks = breaksAll.filter(([i]) => i <= endI).map(([, seq]) => seq);

  // Real time (10.2). origin.get(seg) = [T, U, k].
  const origin = new Map<number, [number, number, number]>([[0, [T0, U0, NOMINAL_K]]]);
  let anchored = false;
  let ratePpm: number | null = null;
  let anchorNote: string | null = null;
  if (arriveI !== null) {
    const a = recs[arriveI];
    const T1 = a.t;
    const U1 = recPhoneMs(a);
    if (segOf[arriveI] === 0) {
      if (T1 > T0 && U1 > U0) {
        anchored = true;
        ratePpm = ((T1 - T0) / 1000 / (U1 - U0) - 1) * 1e6;
        if (!nominal) origin.set(0, [T0, U0, (U1 - U0) / (T1 - T0)]);
      } else {
        anchorNote = 'arrival anchor is not after the seal; time uncorrected';
      }
    } else {
      origin.set(segOf[arriveI], [T1, U1, NOMINAL_K]);
    }
  }

  const realMs = (sg: number, t: number): number | null => {
    const o = origin.get(sg);
    return o === undefined ? null : o[1] + (t - o[0]) * o[2];
  };
  const durS = (sg: number, dtUs: number): number => {
    const o = origin.get(sg);
    const k = o === undefined ? NOMINAL_K : o[2];
    return (dtUs * k) / 1000;
  };

  // Arming (10.3 step 1), walking the span in order.
  const mode = seal.arm_mode;
  const armT2 = T0 + seal.arm_delay_min * 60_000_000;
  let armed = mode === 0;
  let armAt: [number, number] | null = armed ? [0, T0] : null;
  let armedSeq: number | null = armed && recs.length ? recs[0].seq : null;
  const armedFlags: boolean[] = [];
  span.forEach((r, i) => {
    const sg = segOf[i];
    if (!armed && (mode === 2 || mode === 3)) {
      if (sg > 0) {
        // After a time break the delay cannot be measured; judge from here
        // on, which is the strict choice.
        armed = true;
        armAt = [sg, r.t];
      } else if (r.t >= armT2) {
        armed = true;
        armAt = [0, armT2];
      }
    }
    if (
      !armed &&
      (mode === 1 || mode === 3) &&
      r.type === READING &&
      recStatus(r) === 0 &&
      !out(seal, recTemp(r))
    ) {
      armed = true;
      armAt = [sg, r.t];
    }
    if (armed && armedSeq === null) armedSeq = r.seq;
    armedFlags.push(armed);
  });

  // Coverage and no data (10.3 step 2).
  const cov = new Map<number, number>(); // span index -> coverage, µs
  const nodataRaw: [number, number, number][] = []; // [seg, start_t, end_t]
  const gap = (sg: number, a: number, b: number): void => {
    if (b > a) nodataRaw.push([sg, a, b]);
  };

  const arm = armAt as [number, number] | null;
  if (arm !== null && span.length) {
    const segs = Array.from(new Set(segOf.slice(0, endI + 1))).sort((x, y) => x - y);
    for (const sg of segs) {
      if (sg < arm[0]) continue;
      const idxs: number[] = [];
      for (let i = 0; i < span.length; i++) if (segOf[i] === sg) idxs.push(i);
      const segStart = sg === 0 ? T0 : span[idxs[0]].t;
      const segEnd = span[idxs[idxs.length - 1]].t;
      const start = sg === arm[0] ? arm[1] : segStart;
      const rd = idxs.filter((i) => span[i].type === READING && armedFlags[i]);
      if (!rd.length) {
        gap(sg, start, segEnd);
        continue;
      }
      // Lead-in: arming to the first reading, up to 2 periods, is not judged.
      gap(sg, start + P2, span[rd[0]].t);
      rd.forEach((i, j) => {
        const t = span[i].t;
        let b: number | null;
        if (j + 1 < rd.length) b = span[rd[j + 1]].t;
        else if (sg === lastSeg) b = segEnd;
        else b = null; // a time break follows; the gap is unknown
        let c: number;
        if (b === null) {
          c = P;
        } else {
          c = Math.min(b - t, P2);
          gap(sg, t + P2, b);
        }
        if (recStatus(span[i]) !== 0) {
          gap(sg, t, t + c);
          c = 0;
        }
        cov.set(i, c);
      });
    }
  }

  // Merge touching no-data stretches and convert to real time.
  nodataRaw.sort((x, y) => x[0] - y[0] || x[1] - y[1] || x[2] - y[2]);
  const merged: [number, number, number][] = [];
  for (const [sg, a, b] of nodataRaw) {
    const last = merged.length ? merged[merged.length - 1] : null;
    if (last && last[0] === sg && a <= last[2]) last[2] = Math.max(last[2], b);
    else merged.push([sg, a, b]);
  }
  const nodata: Span[] = merged.map(([sg, a, b]) => ({
    seg: sg,
    start_t: a,
    end_t: b,
    start_ms: realMs(sg, a),
    end_ms: realMs(sg, b),
    duration_s: durS(sg, b - a),
  }));
  let nodataS = 0;
  for (const x of nodata) nodataS += x.duration_s as number;

  // Excursions (10.3 steps 3 and 4).
  const covIdx = Array.from(cov.keys()).sort((x, y) => x - y);
  const excursions: Excursion[] = [];
  let cur: Excursion | null = null;
  for (const i of covIdx) {
    const r = span[i];
    if (recStatus(r) !== 0) continue; // no data neither ends nor extends an excursion
    const sg = segOf[i];
    const temp = recTemp(r);
    const c = cov.get(i) as number;
    if (out(seal, temp)) {
      const endMs = realMs(sg, r.t + c);
      if (cur === null) {
        cur = {
          first_seq: r.seq,
          last_seq: r.seq,
          start_ms: realMs(sg, r.t),
          end_ms: endMs,
          duration_s: 0.0,
          peak: temp,
          counted: false,
        };
      }
      cur.last_seq = r.seq;
      cur.end_ms = endMs;
      cur.duration_s += durS(sg, c);
      if (beyond(seal, temp) > beyond(seal, cur.peak)) cur.peak = temp;
    } else if (cur !== null) {
      excursions.push(cur);
      cur = null;
    }
  }
  if (cur !== null) excursions.push(cur);
  const alarmS = seal.alarm_delay_min * 60;
  for (const e of excursions) e.counted = e.duration_s >= alarmS;
  const counted = excursions.filter((e) => e.counted);
  let outS = 0;
  for (const e of counted) outS += e.duration_s;
  let longest: Excursion | null = null;
  for (const e of counted) if (longest === null || e.duration_s > longest.duration_s) longest = e;

  // Fail rules (10.3 step 5). A limit of 0 fails on any counted excursion.
  const fail: string[] = [];
  const single = seal.single_limit_min;
  const total = seal.total_limit_min;
  if (single !== NO_LIMIT && counted.some((e) => single === 0 || e.duration_s > single * 60)) {
    fail.push(
      `an excursion went past the single limit of ${single} min ` +
        `(longest ${f1((longest as Excursion).duration_s / 60)} min)`,
    );
  }
  if (total !== NO_LIMIT && counted.length && (total === 0 || outS > total * 60)) {
    fail.push(`time out of band ${f1(outS / 60)} min is past the total limit of ${total} min`);
  }
  if (seal.drop_rule === 1) {
    const drops = span.filter((r, i) => r.type === DROP && armedFlags[i]).map((r) => r.seq);
    if (drops.length) {
      fail.push(`drop after arming (record ${drops[0]}) and the drop rule is on`);
    }
  }

  // Incomplete (10.3 verdict).
  const inc: string[] = [];
  if (arriveI === null) inc.push('no arrival anchor');
  if (anchorNote) inc.push(anchorNote);
  if (timeBreaks.length) {
    inc.push('time break after power loss at record ' + timeBreaks.join(', '));
  }
  let longestGap = 0.0;
  for (const x of nodata) longestGap = Math.max(longestGap, x.duration_s as number);
  if ((alarmS === 0 && longestGap > 0) || (alarmS > 0 && longestGap > alarmS)) {
    inc.push(`no data for ${f1(longestGap / 60)} min while armed`);
  }
  if (arm === null) inc.push('the trip never armed');
  if (recs.some((r) => r.type === FULL)) inc.push('the log is full');

  const verdict = fail.length ? 'FAIL' : inc.length ? 'INCOMPLETE' : 'PASS';

  // Statistics over armed readings with a value (10.4).
  const vals: number[] = [];
  let peak: Judgement['peak'] = null;
  let peakBeyond = -1;
  for (const i of covIdx) {
    const r = span[i];
    if (recStatus(r) !== 0) continue;
    const temp = recTemp(r);
    vals.push(temp);
    if (out(seal, temp) && beyond(seal, temp) > peakBeyond) {
      peakBeyond = beyond(seal, temp);
      peak = { temp, seq: r.seq, real_ms: realMs(segOf[i], r.t) };
    }
  }

  const rows: Row[] = [];
  const events: Event[] = [];
  recs.forEach((r, i) => {
    const sg = segOf[i];
    const judged = i <= endI;
    const isArmed = judged && armedFlags[i];
    if (r.type === READING) {
      const temp = recStatus(r) === 0 ? recTemp(r) : null;
      rows.push({
        seq: r.seq,
        seg: sg,
        t: r.t,
        real_ms: realMs(sg, r.t),
        temp,
        status: recStatus(r),
        armed: isArmed,
        judged,
        out: temp !== null && out(seal, temp),
        coverage_s: durS(sg, cov.get(i) ?? 0),
      });
    } else {
      events.push({
        seq: r.seq,
        type: TYPE_NAMES[r.type] ?? `0x${r.type.toString(16).padStart(2, '0')}`,
        seg: sg,
        t: r.t,
        real_ms: realMs(sg, r.t),
        detail: detail(r),
        judged,
      });
    }
  });

  // A loop, not Math.min(...vals): a long trip has more readings than a
  // call may take arguments.
  let sum = 0;
  let tMin = Infinity;
  let tMax = -Infinity;
  for (const v of vals) {
    sum += v;
    if (v < tMin) tMin = v;
    if (v > tMax) tMax = v;
  }
  return {
    verdict,
    fail_reasons: fail,
    incomplete_reasons: inc,
    anchored: anchored && !nominal,
    k: (origin.get(0) as [number, number, number])[2],
    rate_error_ppm: ratePpm,
    arrive_seq: arriveI !== null ? recs[arriveI].seq : null,
    span_end_seq: span.length ? span[span.length - 1].seq : null,
    time_breaks: timeBreaks,
    armed: arm !== null,
    armed_seq: armedSeq,
    armed_ms: arm !== null ? realMs(arm[0], arm[1]) : null,
    excursions,
    out_s: outS,
    longest,
    peak,
    t_min: vals.length ? tMin : null,
    t_max: vals.length ? tMax : null,
    t_avg: vals.length ? sum / vals.length : null,
    mkt: vals.length ? meanKinetic(vals.map((v) => v / 100)) : null,
    n_judged_readings: vals.length,
    nodata,
    nodata_s: nodataS,
    rows,
    events,
    after_span: recs.length - span.length,
  };
}

function detail(r: Record): string {
  if (r.type === BOOT) {
    const cause = recCause(r);
    const bits: string[] = [];
    for (let b = 0; b < 32; b++) {
      if ((cause >>> b) & 1) bits.push(RESET_NAMES[b] ?? `bit${b}`);
    }
    return 'cause ' + (bits.length ? bits.join('+') : 'none');
  }
  if (r.type === DROP) return `ff_src 0x${recFfSrc(r).toString(16).padStart(2, '0')}`;
  if (r.type === CELL) return `${recMillivolts(r)} mV`;
  if (r.type === ARRIVE) return `phone time ${recPhoneMs(r)} ms`;
  return '';
}

/** The device's running view, in the units of the signed statement. */
export function deviceSummary(j: Judgement): {
  verdict: number;
  out_s: number;
  longest_s: number;
  t_min: number;
  t_max: number;
} {
  return {
    verdict: j.fail_reasons.length ? DEV_FAIL : j.armed ? DEV_PASS_SO_FAR : DEV_NOT_ARMED,
    out_s: Math.trunc(j.out_s),
    longest_s: j.longest ? Math.trunc(j.longest.duration_s) : 0,
    t_min: j.t_min !== null ? j.t_min : 0x7fff,
    t_max: j.t_max !== null ? j.t_max : NO_TEMP,
  };
}

// ---------------------------------------------------------------------------
// Whole-log check

export interface Report {
  verdict: Verdict;
  invalid_reasons: string[];
  seal: Seal | null;
  statement: Statement | null;
  pubkey: Uint8Array | null;
  key_id: Uint8Array | null;
  key_known: boolean | null; // null: no known keys given
  nonce_match: boolean | null; // null: no nonce given
  n: number;
  h0: Uint8Array | null;
  head: Uint8Array | null;
  judgement: Judgement | null;
  device_agrees: string[]; // disagreements
}

function containsKey(keys: Uint8Array[], kid: Uint8Array): boolean {
  return keys.some((k) => bytesEqual(k, kid));
}

/** Section 10.1. */
async function integrity(lf: ReturnType<typeof parseLogFile>): Promise<{
  why: string[];
  seal: Seal | null;
  m: Statement | null;
  recs: Record[];
}> {
  const why: string[] = [];
  let seal: Seal;
  let m: Statement;
  try {
    seal = parseSeal(lf.seal);
  } catch (e) {
    return { why: [String((e as Error).message)], seal: null, m: null, recs: [] };
  }
  try {
    m = parseStatement(lf.statement);
  } catch (e) {
    return { why: [String((e as Error).message)], seal, m: null, recs: [] };
  }

  // 1. Seal record.
  if (seal.magic !== 'CWSL' || seal.version !== FORMAT_VERSION) {
    why.push('seal record has the wrong magic or version');
  }
  if (seal.reserved.some((x) => x !== 0)) why.push('seal record reserved bytes are not zero');
  if (
    seal.clock > 1 ||
    !(seal.period_s >= 10 && seal.period_s <= 3600) ||
    seal.band_low >= seal.band_high ||
    seal.arm_mode > 3 ||
    seal.drop_rule > 1
  ) {
    why.push('seal record has a setting out of range');
  }

  // 2. Records.
  const recs: Record[] = [];
  for (let n = 1; n <= lf.records.length; n++) {
    const r = parseRecord(lf.records[n - 1]);
    if (r.seq !== n) {
      why.push(`record ${n} has seq ${r.seq}`);
      break;
    }
    if (!(r.type in TYPE_NAMES) || !reservedOk(r)) {
      why.push(`record ${n} has an unknown type or non-zero reserved bytes`);
      break;
    }
    if (r.type === FULL && n !== lf.records.length) {
      why.push(`record ${n} is FULL but more records follow it`);
      break;
    }
    recs.push(r);
  }

  // Statement shape.
  if (m.magic !== 'CWST' || m.version !== FORMAT_VERSION) {
    why.push('statement has the wrong magic or version');
  }
  if ((m.kind !== KIND_TAP && m.kind !== KIND_READOUT) || m.verdict > 3) {
    why.push('statement kind or verdict out of range');
  }
  if (m.flags & ~FLAGS_KNOWN || m.reserved.some((x) => x !== 0)) {
    why.push('statement reserved bits are not zero');
  }
  if (m.shipment_id !== seal.shipment_id) {
    why.push('statement shipment ID differs from the seal record');
  }

  // 3. Chain.
  const [h0, head] = chain(lf.seal, lf.records);
  if (!bytesEqual(m.h0, h0)) why.push('statement h0 does not match the seal record');
  if (m.n !== lf.records.length) {
    why.push(`statement covers ${m.n} records but the log has ${lf.records.length}`);
  }
  if (!bytesEqual(m.head, head)) why.push('chain head does not match the statement');

  // 4. Keys and device.
  const kid = keyIdOf(lf.pubkey);
  if (!bytesEqual(kid, m.key_id) || !bytesEqual(kid, seal.key_id)) {
    why.push('key ID does not match the public key');
  }
  if (!bytesEqual(m.device_id, seal.device_id)) {
    why.push('statement device ID differs from the seal record');
  }

  // 5. Signature.
  if (!(await checkSignature(lf.pubkey, lf.statement, lf.signature))) {
    why.push('signature does not verify');
  }

  return { why, seal, m, recs };
}

/**
 * Check a log file (FORMAT.md section 12) and judge the trip.
 * nonce: the 16 bytes this phone sent with SIGN, if any.
 * knownKeys: key IDs (8 bytes) the reader already trusts.
 */
export async function verifyLog(
  data: Uint8Array,
  nonce: Uint8Array | null = null,
  knownKeys: Uint8Array[] | null = null,
): Promise<Report> {
  const rep: Report = {
    verdict: 'INVALID',
    invalid_reasons: [],
    seal: null,
    statement: null,
    pubkey: null,
    key_id: null,
    key_known: null,
    nonce_match: null,
    n: 0,
    h0: null,
    head: null,
    judgement: null,
    device_agrees: [],
  };
  let lf: ReturnType<typeof parseLogFile>;
  try {
    lf = parseLogFile(data);
  } catch (e) {
    if (!(e instanceof FormatError)) throw e;
    rep.invalid_reasons = [e.message];
    return rep;
  }

  const { why, seal, m, recs } = await integrity(lf);
  rep.invalid_reasons = why;
  rep.seal = seal;
  rep.statement = m;
  rep.pubkey = lf.pubkey;
  rep.key_id = keyIdOf(lf.pubkey);
  rep.n = lf.records.length;
  if (knownKeys !== null) rep.key_known = containsKey(knownKeys, rep.key_id);
  if (nonce !== null && m !== null) rep.nonce_match = bytesEqual(m.nonce, nonce);
  if (why.length || seal === null || m === null) return rep;

  rep.h0 = m.h0;
  rep.head = m.head;
  const j = judge(seal, recs);
  rep.judgement = j;
  rep.verdict = j.verdict;
  rep.device_agrees = compareDevice(m, recs, j);
  return rep;
}

/**
 * Where the device's signed running summary differs from the verifier.
 * The device counts in uncorrected time, so its seconds may differ by the
 * clock error; a difference here is reported, not judged.
 */
function compareDevice(m: Statement, recs: Record[], j: Judgement): string[] {
  const diffs: string[] = [];
  const count = (type: number): number => recs.filter((r) => r.type === type).length;
  const counts: [string, number, number][] = [
    ['readings', m.readings, count(READING)],
    ['drops', m.drops, count(DROP)],
    ['boots', m.boots, count(BOOT)],
    ['taps', m.taps, count(TAP)],
  ];
  for (const [name, dev, log] of counts) {
    if (dev !== log) diffs.push(`${name}: device says ${dev}, log has ${log}`);
  }
  // Seconds: allow the clock error plus one second of rounding.
  const slack = 1 + Math.abs(j.rate_error_ppm ?? 0) * 1e-6 * Math.max(j.out_s, 1);
  if (Math.abs(m.out_s - j.out_s) > slack) {
    diffs.push(`out of band: device says ${m.out_s} s, verifier ${j.out_s.toFixed(0)} s`);
  }
  return diffs;
}

/** Numbers another verifier must reproduce (vectors/*.json, `expected`). */
export function summary(rep: Report): { [k: string]: unknown } {
  if (rep.verdict === 'INVALID' || rep.judgement === null) return { verdict: 'INVALID' };
  const j = rep.judgement;
  const r3 = (v: number | null): number | null => (v === null ? null : Math.round(v * 1000) / 1000);
  return {
    verdict: rep.verdict,
    fail_reasons: j.fail_reasons.length,
    incomplete_reasons: j.incomplete_reasons.length,
    n: rep.n,
    head: hex(rep.head as Uint8Array),
    key_id: hex(rep.key_id as Uint8Array),
    anchored: j.anchored,
    rate_error_ppm: r3(j.rate_error_ppm),
    time_breaks: j.time_breaks,
    armed_seq: j.armed_seq,
    out_s: r3(j.out_s),
    longest_s: j.longest ? r3(j.longest.duration_s) : 0,
    excursions: j.excursions.length,
    counted_excursions: j.excursions.filter((e) => e.counted).length,
    peak: j.peak ? j.peak.temp : null,
    t_min: j.t_min,
    t_max: j.t_max,
    t_avg: r3(j.t_avg),
    mkt_c: r3(j.mkt),
    nodata_s: r3(j.nodata_s),
    drops: j.events.filter((e) => e.type === 'DROP').length,
    boots: j.events.filter((e) => e.type === 'BOOT').length,
    taps: j.events.filter((e) => e.type === 'TAP').length,
    buttons: j.events.filter((e) => e.type === 'BUTTON').length,
  };
}

// ---------------------------------------------------------------------------
// Link check (FORMAT.md section 7)

export interface LinkReport {
  valid: boolean;
  reasons: string[];
  statement: Statement | null;
  pubkey: Uint8Array | null;
  key_id: Uint8Array | null;
  key_known: boolean | null;
}

/** Check a whole link, or just its fragment (`cw1.M.S.P`, with or without `#`). */
export async function verifyLink(
  urlOrFragment: string,
  knownKeys: Uint8Array[] | null = null,
): Promise<LinkReport> {
  const rep: LinkReport = {
    valid: false,
    reasons: [],
    statement: null,
    pubkey: null,
    key_id: null,
    key_known: null,
  };
  let parts: ReturnType<typeof parseLink>;
  let m: Statement;
  try {
    const url = urlOrFragment.includes('#') ? urlOrFragment : '#' + urlOrFragment;
    parts = parseLink(url);
    m = parseStatement(parts.m);
  } catch (e) {
    if (!(e instanceof FormatError)) throw e;
    rep.reasons = [e.message];
    return rep;
  }
  const why: string[] = [];
  const kid = keyIdOf(parts.p);
  if (m.magic !== 'CWST' || m.version !== FORMAT_VERSION) {
    why.push('statement has the wrong magic or version');
  }
  if (!bytesEqual(kid, m.key_id)) why.push('key ID does not match the public key');
  if (!(await checkSignature(parts.p, parts.m, parts.s))) why.push('signature does not verify');
  rep.valid = why.length === 0;
  rep.reasons = why;
  rep.statement = m;
  rep.pubkey = parts.p;
  rep.key_id = kid;
  if (knownKeys !== null) rep.key_known = containsKey(knownKeys, kid);
  return rep;
}
