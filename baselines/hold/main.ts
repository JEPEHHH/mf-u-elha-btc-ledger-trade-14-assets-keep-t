// Baseline: hold. It answers {"action":"hold"} to every candle line, so it never trades: it keeps exactly the
// starting 1 BTC with no drawdown (score 1,000,000,000,000 pBTC). It is the null entry: with no filled trade of its
// own it ranks below every entry that traded and takes no prize (the rules' bar: "Holding the starting 1 BTC is not
// an entry").
//
// The protocol (agent-fun/btc-ledger/v1), one JSON object per line each way, nothing else on either stream:
//   - In: one closed 15-minute candle per line, quoted in BTC, keys in this order and no spaces:
//       {"asset":"ETH","t":<close, ms since the epoch>,"open":"…","high":"…","low":"…","close":"…","volume":"0"}
//     Prices are decimal integer strings in pBTC (10^-12 BTC) per whole unit; volume is always "0". Each 15-minute
//     step sends one line per asset in the order ETH, SOL, RAY (an asset with no recorded candle gets no line, and at a
//     step where BTC has no candle no asset gets one).
//   - Out: exactly one decision per input line, for that line's asset, written before the next line is sent:
//       {"action":"hold"}  |  {"action":"buy","pct":N}  |  {"action":"sell","pct":N}   (N a whole number 20 to 100)
//     Any other answer counts as a hold. No hello comes first and nothing comes after the last line: stdin ends.
//   - Read lines until end of input, then exit. A second line for one candle, a line over 64 KiB, writing after the
//     last line, exiting before the last line is answered or over 1 MiB of stderr fails the run.
//
// Laid out like an entrant's repository: the grader runs `node /bot/main.ts` with this directory mounted at /bot.
// One file, no import, erasable TypeScript (node 22 runs it as it is). Lines are split on "\n" alone, never on a
// lone "\r"; every line read is answered, an empty one or one it cannot read with a hold.

const HOLD = '{"action":"hold"}\n';

/**
 * Every line of stdin, split on "\n" alone and decoded as UTF-8: a "\r" stays inside its line (the replay never sends
 * one), an empty line is a line, and a last line with no newline is yielded too. Each is answered before the next is
 * read on.
 */
async function* stdinLines(): AsyncGenerator<string> {
  let rest: Buffer = Buffer.alloc(0);
  for await (const chunk of process.stdin as AsyncIterable<Buffer>) {
    rest = rest.length === 0 ? chunk : Buffer.concat([rest, chunk]);
    for (let nl = rest.indexOf(0x0a); nl !== -1; nl = rest.indexOf(0x0a)) {
      yield rest.subarray(0, nl).toString('utf8');
      rest = rest.subarray(nl + 1);
    }
  }
  if (rest.length > 0) yield rest.toString('utf8');
}

for await (const _line of stdinLines()) {
  // Wait for the pipe to take the answer before reading on: one line out per line in, in lockstep.
  if (!process.stdout.write(HOLD)) await new Promise<void>((resolve) => process.stdout.once('drain', resolve));
}
