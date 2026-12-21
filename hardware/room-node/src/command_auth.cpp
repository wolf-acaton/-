// Signed commands (issue #115). See command_auth.h.

#include "command_auth.h"

#include <mbedtls/md.h>  // part of the ESP32 core, not a new library
#include <string.h>
#include <time.h>

static const time_t CLOCK_IS_SET_AFTER = 1704067200;  // 2024-01-01: before this the clock was never set

// SHA-256 of one or two pieces of text, with the basic mbedtls_md functions only.
static bool sha256(const uint8_t *a, size_t aLen, const uint8_t *b, size_t bLen, uint8_t out[32]) {
  mbedtls_md_context_t ctx;
  mbedtls_md_init(&ctx);
  int failed = mbedtls_md_setup(&ctx, mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), 0);
  if (!failed) failed = mbedtls_md_starts(&ctx);
  if (!failed) failed = mbedtls_md_update(&ctx, a, aLen);
  if (!failed && bLen) failed = mbedtls_md_update(&ctx, b, bLen);
  if (!failed) failed = mbedtls_md_finish(&ctx, out);
  mbedtls_md_free(&ctx);
  return !failed;
}

// HMAC-SHA256 (RFC 2104), built on SHA-256 by hand: the ESP32 core's mbedtls has no mbedtls_md_hmac* (#131).
// The result is exactly hmac.new(key, text, sha256) in backend/command_signature.py.
static bool hmacSha256(const String &key, const String &text, uint8_t mac[32]) {
  uint8_t block[64] = {0};  // the key, padded with zeros to the SHA-256 block size
  if (key.length() > sizeof(block)) {
    if (!sha256((const uint8_t *)key.c_str(), key.length(), nullptr, 0, block)) return false;
  } else {
    memcpy(block, key.c_str(), key.length());
  }
  uint8_t pad[64], inner[32];
  for (int i = 0; i < 64; i++) pad[i] = block[i] ^ 0x36;
  if (!sha256(pad, sizeof(pad), (const uint8_t *)text.c_str(), text.length(), inner)) return false;
  for (int i = 0; i < 64; i++) pad[i] = block[i] ^ 0x5c;
  return sha256(pad, sizeof(pad), inner, sizeof(inner), mac);
}

static String signatureOf(const String &key, const String &stamp, const String &body) {
  uint8_t mac[32];
  if (!hmacSha256(key, stamp + "\n" + body, mac)) return "";
  char hex[65];
  for (int i = 0; i < 32; i++) snprintf(hex + i * 2, 3, "%02x", mac[i]);
  return String(hex);
}

// Always goes over all the characters, so the time it takes does not tell how many were right.
static bool sameText(const String &a, const String &b) {
  if (a.length() != b.length()) return false;
  uint8_t different = 0;
  for (size_t i = 0; i < a.length(); i++) different |= a[i] ^ b[i];
  return different == 0;
}

static bool isTime(const String &text) {
  if (text.length() == 0 || text.length() > 10) return false;
  for (size_t i = 0; i < text.length(); i++)
    if (text[i] < '0' || text[i] > '9') return false;
  return true;
}

// The commands already obeyed. The age check alone is not enough: a recording still works for a minute,
// and longer if somebody sets the clock of the controller back. Kept until reboot.
static const size_t OBEYED_MAX = 32;
static String obeyed[OBEYED_MAX];
static size_t nextObeyed = 0;
static long long newest = 0;  // the latest signing time of a command that was obeyed

static bool usedBefore(const String &given, long long stamp) {
  if (stamp < newest - COMMAND_MAX_AGE_SEC) return true;
  for (size_t i = 0; i < OBEYED_MAX; i++)
    if (obeyed[i] == given) return true;
  return false;
}

String commandError(const String &key, const String &stamp, const String &given, const String &body) {
  if (key.length() == 0) return "this room has no key";
  if (given.length() == 0 || !isTime(stamp)) return "the command is not signed";
  String expected = signatureOf(key, stamp, body);
  if (expected.length() == 0 || !sameText(given, expected)) return "wrong signature";
  time_t now = time(nullptr);
  if (now < CLOCK_IS_SET_AFTER) return "the controller does not know the time yet";
  long long signedAt = strtoll(stamp.c_str(), nullptr, 10);
  long long age = (long long)now - signedAt;
  if (age > COMMAND_MAX_AGE_SEC || age < -COMMAND_MAX_AGE_SEC)
    return "the command is too old (or the clocks do not match)";
  if (usedBefore(given, signedAt)) return "the command was already used";
  if (signedAt > newest) newest = signedAt;
  obeyed[nextObeyed] = given;
  nextObeyed = (nextObeyed + 1) % OBEYED_MAX;
  return "";
}
