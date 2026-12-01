// The TypeScript verifier against the shared vectors in vectors/. Each JSON
// says what any verifier must find; the Python verifier made them.
import { strict as assert } from 'node:assert';
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { test } from 'node:test';

import {
  FILE_HEADER_LEN,
  fromHex,
  hex,
  parseFragment,
  sha256,
  summary,
  verifyLink,
  verifyLog,
} from '../src/index';

const VECTORS = join(__dirname, '..', '..', '..', 'vectors');

interface Vector {
  name: string;
  file?: string;
  nonce?: string | null;
  key_id?: string;
  expected?: { [k: string]: unknown };
  link?: string;
  link_valid?: boolean;
}

const vectors: Vector[] = readdirSync(VECTORS)
  .filter((f) => f.endsWith('.json'))
  .sort()
  .map((f) => JSON.parse(readFileSync(join(VECTORS, f), 'utf-8')) as Vector);

function load(file: string): Uint8Array {
  return new Uint8Array(readFileSync(join(VECTORS, file)));
}

/**
 * Numbers match to the vectors' three decimals (Python's round and
 * Math.round can differ in the last place); everything else exactly.
 */
function same(key: string, got: unknown, want: unknown): void {
  if (typeof want === 'number' && typeof got === 'number') {
    assert.ok(Math.abs(got - want) <= 0.0015, `${key}: got ${got}, want ${want}`);
  } else {
    assert.deepEqual(got, want, key);
  }
}

test('there are vectors to check', () => {
  assert.ok(vectors.length >= 12, `only ${vectors.length} vectors in ${VECTORS}`);
});

for (const v of vectors) {
  if (v.file) {
    test(`log ${v.name}`, async () => {
      const nonce = v.nonce ? fromHex(v.nonce) : null;
      const rep = await verifyLog(load(v.file as string), nonce);
      const got = summary(rep);
      const want = v.expected as { [k: string]: unknown };
      assert.deepEqual(Object.keys(got).sort(), Object.keys(want).sort(), 'summary keys');
      for (const k of Object.keys(want)) same(k, got[k], want[k]);
      if (rep.verdict !== 'INVALID') {
        assert.equal(rep.nonce_match, true, 'nonce');
        assert.deepEqual(rep.device_agrees, [], 'device summary agrees');
      }
    });
  }
  if (v.link) {
    test(`link ${v.name}`, async () => {
      const rep = await verifyLink(v.link as string);
      assert.equal(rep.valid, v.link_valid, rep.reasons.join('; '));
      if (rep.valid && v.key_id) assert.equal(hex(rep.key_id as Uint8Array), v.key_id);
    });
  }
}

test('every one-byte edit of the hand trip is INVALID', async () => {
  const data = load('hand.cwlog');
  assert.equal((await verifyLog(data)).verdict, 'FAIL');
  for (let i = 0; i < data.length; i++) {
    for (const x of [0x01, 0x80]) {
      const bad = data.slice();
      bad[i] ^= x;
      const rep = await verifyLog(bad);
      assert.equal(rep.verdict, 'INVALID', `byte ${i} xor ${x}`);
    }
  }
});

test('a cut log file is INVALID', async () => {
  const data = load('clean.cwlog');
  for (const cut of [1, 15, 16, 32, data.length - FILE_HEADER_LEN + 1]) {
    const rep = await verifyLog(data.slice(0, data.length - cut));
    assert.equal(rep.verdict, 'INVALID', `cut ${cut}`);
  }
});

test('every one-character edit of a link fragment is refused', async () => {
  const link = (vectors.find((v) => v.name === 'clean') as Vector).link as string;
  assert.ok((await verifyLink(link)).valid);
  const frag = link.slice(link.indexOf('#') + 1);
  // The fragment alone, as the page reads it from location.hash, works too.
  assert.ok((await verifyLink('#' + frag)).valid);
  assert.ok((await verifyLink(frag)).valid);
  for (let i = 0; i < frag.length; i++) {
    const c = frag[i] === 'A' ? 'B' : 'A';
    const bad = frag.slice(0, i) + c + frag.slice(i + 1);
    const rep = await verifyLink(bad);
    assert.equal(rep.valid, false, `char ${i}`);
  }
});

test('non-canonical base64url is refused', () => {
  const link = (vectors.find((v) => v.name === 'clean') as Vector).link as string;
  const frag = link.slice(link.indexOf('#') + 1);
  const parts = frag.split('.');
  // The signature is 64 bytes: 86 characters, the last carrying 4 spare bits.
  const last = parts[2][85];
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_';
  const sib = alphabet[alphabet.indexOf(last) ^ 1];
  parts[2] = parts[2].slice(0, 85) + sib;
  assert.throws(() => parseFragment(parts.join('.')), /non-canonical/);
});

test('SHA-256 known answers', () => {
  const enc = new TextEncoder();
  const cases: [string, string][] = [
    ['', 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855'],
    ['abc', 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'],
    [
      'abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq',
      '248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1',
    ],
  ];
  for (const [msg, want] of cases) assert.equal(hex(sha256(enc.encode(msg))), want, msg);
  assert.equal(
    hex(sha256(new Uint8Array(1000000).fill(0x61))),
    'cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0',
  );
  for (let n = 50; n < 140; n++) {
    // Agrees with Node's own hash across both padding boundaries.
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const nodeHash = require('node:crypto').createHash('sha256');
    const b = new Uint8Array(n).map((_, i) => (i * 7 + n) & 0xff);
    assert.equal(hex(sha256(b)), nodeHash.update(b).digest('hex'), `length ${n}`);
  }
});
