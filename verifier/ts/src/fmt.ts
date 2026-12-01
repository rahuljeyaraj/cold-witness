// Byte layouts from docs/FORMAT.md, version 1. A port of
// verifier/coldwitness/fmt.py: pure parsing, no rules. Section numbers
// refer to FORMAT.md.
// MIT licence, part of Cold-witness.

import { sha256 } from './sha256';

export const FORMAT_VERSION = 1;

// Section 3: event types.
export const READING = 0x01;
export const BOOT = 0x02;
export const DROP = 0x03;
export const TAP = 0x04;
export const CELL = 0x05;
export const ARRIVE = 0x06;
export const FULL = 0x07;
export const BUTTON = 0x08;
export const TYPE_NAMES: { [type: number]: string } = {
  [READING]: 'READING',
  [BOOT]: 'BOOT',
  [DROP]: 'DROP',
  [TAP]: 'TAP',
  [CELL]: 'CELL',
  [ARRIVE]: 'ARRIVE',
  [FULL]: 'FULL',
  [BUTTON]: 'BUTTON',
};

export const NO_TEMP = -0x8000; // 0x8000 as i16
export const NO_LIMIT = 0xffff;

// Zephyr hwinfo RESET_* bit numbers (zephyr/drivers/hwinfo.h).
export const RESET_NAMES: { [bit: number]: string } = {
  0: 'PIN',
  1: 'SOFTWARE',
  2: 'BROWNOUT',
  3: 'POR',
  4: 'WATCHDOG',
  5: 'DEBUG',
  6: 'SECURITY',
  7: 'LOW_POWER_WAKE',
  8: 'CPU_LOCKUP',
  9: 'PARITY',
  10: 'PLL',
  11: 'CLOCK',
  12: 'HARDWARE',
  13: 'USER',
  14: 'TEMPERATURE',
  15: 'BOOTLOADER',
  16: 'FLASH',
};

export const RECORD_LEN = 16;
export const SEAL_LEN = 128;
export const STATEMENT_LEN = 160;
export const SIG_LEN = 64;
export const PUBKEY_LEN = 65;

/** Bytes that do not follow FORMAT.md. */
export class FormatError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'FormatError';
  }
}

export { sha256 };

/** Section 1: first 8 bytes of SHA-256 of the 65-byte public key. */
export function keyIdOf(pubkey: Uint8Array): Uint8Array {
  return sha256(pubkey).subarray(0, 8);
}

export function hex(b: Uint8Array): string {
  let s = '';
  for (let i = 0; i < b.length; i++) s += (b[i] < 16 ? '0' : '') + b[i].toString(16);
  return s;
}

export function fromHex(s: string): Uint8Array {
  if (s.length % 2 || /[^0-9a-fA-F]/.test(s)) throw new FormatError('not hex');
  const out = new Uint8Array(s.length / 2);
  for (let i = 0; i < out.length; i++) out[i] = parseInt(s.substr(i * 2, 2), 16);
  return out;
}

export function bytesEqual(a: Uint8Array, b: Uint8Array): boolean {
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
  return true;
}

export function concat(a: Uint8Array, b: Uint8Array): Uint8Array {
  const out = new Uint8Array(a.length + b.length);
  out.set(a);
  out.set(b, a.length);
  return out;
}

function allZero(b: Uint8Array): boolean {
  for (let i = 0; i < b.length; i++) if (b[i]) return false;
  return true;
}

// Little-endian readers. Numbers up to 2^53 are exact, and every field here
// is below that: u48 device time, u64 phone ms (year 2026 is about 2^41),
// u64 seal_t and t_sign with their upper 16 bits zero.
function u16(b: Uint8Array, o: number): number {
  return b[o] | (b[o + 1] << 8);
}
function i16(b: Uint8Array, o: number): number {
  const v = u16(b, o);
  return v >= 0x8000 ? v - 0x10000 : v;
}
function u24(b: Uint8Array, o: number): number {
  return b[o] | (b[o + 1] << 8) | (b[o + 2] << 16);
}
function u32(b: Uint8Array, o: number): number {
  return (b[o] | (b[o + 1] << 8) | (b[o + 2] << 16) | (b[o + 3] << 24)) >>> 0;
}
function u48(b: Uint8Array, o: number): number {
  return u32(b, o) + u16(b, o + 4) * 0x100000000;
}
function u64(b: Uint8Array, o: number): number {
  return u32(b, o) + u32(b, o + 4) * 0x100000000;
}

const utf8 = new TextDecoder('utf-8');

/** Fixed-length text: trailing zero bytes stripped, bad UTF-8 replaced. */
function text(b: Uint8Array): string {
  let end = b.length;
  while (end > 0 && b[end - 1] === 0) end--;
  return utf8.decode(b.subarray(0, end));
}

// ---------------------------------------------------------------------------
// Sections 2 and 3: the record

export interface Record {
  seq: number;
  type: number;
  t: number; // device time, microseconds
  data: Uint8Array; // 6 bytes
}

export function parseRecord(b: Uint8Array): Record {
  if (b.length !== RECORD_LEN) throw new FormatError('record must be 16 bytes');
  return { seq: u24(b, 0), type: b[3], t: u48(b, 4), data: b.slice(10, 16) };
}

// Typed views of `data`. They do not check reserved bytes; reservedOk does.
export const recTemp = (r: Record): number => i16(r.data, 0);
export const recStatus = (r: Record): number => r.data[2];
export const recCause = (r: Record): number => u32(r.data, 0);
export const recFfSrc = (r: Record): number => r.data[0];
export const recMillivolts = (r: Record): number => u16(r.data, 0);
export const recPhoneMs = (r: Record): number => u48(r.data, 0);

/** Section 3: unused bytes of `data` are zero, and READING is consistent. */
export function reservedOk(r: Record): boolean {
  const d = r.data;
  switch (r.type) {
    case READING:
      if (!allZero(d.subarray(3)) || recStatus(r) > 2) return false;
      // temp is 0x8000 unless status is 0.
      return recStatus(r) === 0 || recTemp(r) === NO_TEMP;
    case BOOT:
      return allZero(d.subarray(4));
    case DROP:
      return allZero(d.subarray(1));
    case TAP:
    case FULL:
    case BUTTON:
      return allZero(d);
    case CELL:
      return allZero(d.subarray(2));
    case ARRIVE:
      return true;
    default:
      return false;
  }
}

// ---------------------------------------------------------------------------
// Section 4: the seal record

export interface Seal {
  magic: string;
  version: number;
  clock: number; // 0 RC, 1 crystal
  period_s: number;
  device_id: Uint8Array;
  key_id: Uint8Array;
  fw_build: Uint8Array;
  fw_version: number;
  capacity: number;
  seal_phone_ms: number;
  seal_t: number;
  shipment_id: string;
  note: string;
  band_low: number;
  band_high: number;
  arm_mode: number;
  drop_rule: number;
  arm_delay_min: number;
  alarm_delay_min: number;
  single_limit_min: number;
  total_limit_min: number;
  ff_threshold: number;
  ff_duration: number;
  reserved: Uint8Array;
}

function ascii(b: Uint8Array): string {
  return String.fromCharCode(...Array.from(b));
}

export function parseSeal(b: Uint8Array): Seal {
  if (b.length !== SEAL_LEN) throw new FormatError('seal record must be 128 bytes');
  return {
    magic: ascii(b.subarray(0, 4)),
    version: b[4],
    clock: b[5],
    period_s: u16(b, 6),
    device_id: b.slice(8, 16),
    key_id: b.slice(16, 24),
    fw_build: b.slice(24, 32),
    fw_version: u32(b, 32),
    capacity: u32(b, 36),
    seal_phone_ms: u64(b, 40),
    seal_t: u64(b, 48),
    shipment_id: text(b.subarray(56, 72)),
    note: text(b.subarray(72, 104)),
    band_low: i16(b, 104),
    band_high: i16(b, 106),
    arm_mode: b[108],
    drop_rule: b[109],
    arm_delay_min: u16(b, 110),
    alarm_delay_min: u16(b, 112),
    single_limit_min: u16(b, 114),
    total_limit_min: u16(b, 116),
    ff_threshold: b[118],
    ff_duration: b[119],
    reserved: b.slice(120, 128),
  };
}

// ---------------------------------------------------------------------------
// Section 6: the signed statement

export const KIND_TAP = 1;
export const KIND_READOUT = 2;

export const DEV_NOT_SEALED = 0;
export const DEV_NOT_ARMED = 1;
export const DEV_PASS_SO_FAR = 2;
export const DEV_FAIL = 3;

export const FLAG_ARRIVED = 1 << 0;
export const FLAG_FULL = 1 << 1;
export const FLAG_TIME_BREAK = 1 << 2;
export const FLAG_NO_VALUE = 1 << 3;
export const FLAG_DROP = 1 << 4;
export const FLAGS_KNOWN = 0x1f;

export interface Statement {
  magic: string;
  version: number;
  kind: number;
  verdict: number;
  flags: number;
  device_id: Uint8Array;
  key_id: Uint8Array;
  shipment_id: string;
  h0: Uint8Array;
  n: number;
  head: Uint8Array;
  t_sign: number;
  nonce: Uint8Array;
  readings: number;
  elapsed_s: number;
  out_s: number;
  longest_s: number;
  t_min: number;
  t_max: number;
  drops: number;
  boots: number;
  taps: number;
  reserved: Uint8Array;
}

export function parseStatement(b: Uint8Array): Statement {
  if (b.length !== STATEMENT_LEN) throw new FormatError('statement must be 160 bytes');
  return {
    magic: ascii(b.subarray(0, 4)),
    version: b[4],
    kind: b[5],
    verdict: b[6],
    flags: b[7],
    device_id: b.slice(8, 16),
    key_id: b.slice(16, 24),
    shipment_id: text(b.subarray(24, 40)),
    h0: b.slice(40, 72),
    n: u32(b, 72),
    head: b.slice(76, 108),
    t_sign: u64(b, 108),
    nonce: b.slice(116, 132),
    readings: u32(b, 132),
    elapsed_s: u32(b, 136),
    out_s: u32(b, 140),
    longest_s: u32(b, 144),
    t_min: i16(b, 148),
    t_max: i16(b, 150),
    drops: u16(b, 152),
    boots: u16(b, 154),
    taps: u16(b, 156),
    reserved: b.slice(158, 160),
  };
}

// ---------------------------------------------------------------------------
// Section 7: the NFC link

export const LINK_TAG = 'cw1';

const B64U = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_';

/** base64url, RFC 4648 section 5, no padding. */
export function b64u(b: Uint8Array): string {
  let s = '';
  let i = 0;
  for (; i + 3 <= b.length; i += 3) {
    const v = (b[i] << 16) | (b[i + 1] << 8) | b[i + 2];
    s += B64U[v >> 18] + B64U[(v >> 12) & 63] + B64U[(v >> 6) & 63] + B64U[v & 63];
  }
  const rest = b.length - i;
  if (rest === 1) {
    const v = b[i] << 16;
    s += B64U[v >> 18] + B64U[(v >> 12) & 63];
  } else if (rest === 2) {
    const v = (b[i] << 16) | (b[i + 1] << 8);
    s += B64U[v >> 18] + B64U[(v >> 12) & 63] + B64U[(v >> 6) & 63];
  }
  return s;
}

/** Decode base64url without padding. Rejects anything else. */
export function unb64u(s: string): Uint8Array {
  if (s.length % 4 === 1) throw new FormatError('not base64url');
  const out = new Uint8Array(Math.floor((s.length * 3) / 4));
  let acc = 0;
  let bits = 0;
  let o = 0;
  for (let i = 0; i < s.length; i++) {
    const v = B64U.indexOf(s[i]);
    if (v < 0) throw new FormatError('not base64url');
    acc = ((acc << 6) | v) & 0xffffff;
    bits += 6;
    if (bits >= 8) {
      bits -= 8;
      out[o++] = (acc >> bits) & 0xff;
    }
  }
  return out;
}

export interface LinkParts {
  m: Uint8Array;
  s: Uint8Array;
  p: Uint8Array;
}

/** Parse the fragment `cw1.M.S.P`, with or without the leading `#`. */
export function parseFragment(frag: string): LinkParts {
  if (frag.startsWith('#')) frag = frag.slice(1);
  const parts = frag.split('.');
  if (parts.length !== 4 || parts[0] !== LINK_TAG) {
    throw new FormatError('fragment is not cw1.M.S.P');
  }
  const m = unb64u(parts[1]);
  const s = unb64u(parts[2]);
  const p = unb64u(parts[3]);
  if (m.length !== STATEMENT_LEN || s.length !== SIG_LEN || p.length !== PUBKEY_LEN) {
    throw new FormatError('wrong field length in link');
  }
  // Reject non-canonical base64url (trailing bits set), so one statement
  // has exactly one spelling.
  if (b64u(m) !== parts[1] || b64u(s) !== parts[2] || b64u(p) !== parts[3]) {
    throw new FormatError('non-canonical base64url in link');
  }
  return { m, s, p };
}

/** Return (M, S, P) from a whole link, or throw FormatError. */
export function parseLink(url: string): LinkParts {
  const i = url.indexOf('#');
  if (i < 0) throw new FormatError('link has no fragment');
  return parseFragment(url.slice(i + 1));
}

// ---------------------------------------------------------------------------
// Section 12: the log file

export const FILE_MAGIC = 'CWLF';
export const FILE_HEADER_LEN = 8 + PUBKEY_LEN + STATEMENT_LEN + SIG_LEN + SEAL_LEN; // 425

export interface LogFile {
  pubkey: Uint8Array;
  statement: Uint8Array; // raw M, 160 bytes
  signature: Uint8Array; // raw r || s, 64 bytes
  seal: Uint8Array; // raw seal record, 128 bytes
  records: Uint8Array[]; // raw 16-byte records
}

export function parseLogFile(b: Uint8Array): LogFile {
  if (b.length < FILE_HEADER_LEN || ascii(b.subarray(0, 4)) !== FILE_MAGIC) {
    throw new FormatError('not a Cold-witness log file');
  }
  if (b[4] !== FORMAT_VERSION || !allZero(b.subarray(5, 8))) {
    throw new FormatError('unknown log file version');
  }
  if ((b.length - FILE_HEADER_LEN) % RECORD_LEN) {
    throw new FormatError('log file length is not header plus whole records');
  }
  let o = 8;
  const pubkey = b.slice(o, o + PUBKEY_LEN);
  o += PUBKEY_LEN;
  const statement = b.slice(o, o + STATEMENT_LEN);
  o += STATEMENT_LEN;
  const signature = b.slice(o, o + SIG_LEN);
  o += SIG_LEN;
  const seal = b.slice(o, o + SEAL_LEN);
  o += SEAL_LEN;
  const records: Uint8Array[] = [];
  for (let i = o; i < b.length; i += RECORD_LEN) records.push(b.slice(i, i + RECORD_LEN));
  return { pubkey, statement, signature, seal, records };
}
