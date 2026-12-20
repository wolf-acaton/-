// Signed commands (issue #115). See command_auth.h.

#include "command_auth.h"

#include <mbedtls/md.h>  // part of the ESP32 core, not a new library
#include <time.h>

static const time_t CLOCK_IS_SET_AFTER = 1704067200;  // 2024-01-01: before this the clock was never set

static String signatureOf(const String &key, const String &stamp, const String &body) {
  String text = stamp + "\n" + body;
  uint8_t mac[32];
  // HMAC-SHA256 step by step: the one-call mbedtls_md_hmac is not declared in the ESP32 core's mbedtls (#131).
  mbedtls_md_context_t ctx;
  mbedtls_md_init(&ctx);
  int failed = mbedtls_md_setup(&ctx, mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), 1);
  if (!failed) failed = mbedtls_md_hmac_starts(&ctx, (const unsigned char *)key.c_str(), key.length());
  if (!failed) failed = mbedtls_md_hmac_update(&ctx, (const unsigned char *)text.c_str(), text.length());
  if (!failed) failed = mbedtls_md_hmac_finish(&ctx, mac);
  mbedtls_md_free(&ctx);
  if (failed) return "";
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
