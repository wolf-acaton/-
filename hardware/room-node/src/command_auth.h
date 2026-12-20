// Signed commands (issue #115): the controller obeys only the server.
//
// Every command carries the time it was sent and a signature made with the room's command key
// (COMMAND_KEY in config.h, which is never sent over the network).
// The signature is HMAC-SHA256 of: the time (seconds since 1970), a newline, and the body
// exactly as sent. The server calculates it in backend/command_signature.py: change one - change both.
// The checks here are the same as in the simulator (hardware/simulator/command_auth.py).
#pragma once
#include <Arduino.h>

#define COMMAND_TIME_HEADER "X-Aklima-Time"
#define COMMAND_SIGNATURE_HEADER "X-Aklima-Signature"
const long COMMAND_MAX_AGE_SEC = 60;  // an older command may be a recording that somebody sends again

// Why the command must be refused, or "" when it is really from the server.
// stamp, given: the values of the two headers. body: exactly as it arrived.
// A command that passes is remembered, and refused if it is sent again.
// A controller that does not know the time refuses everything: it cannot tell old from new.
String commandError(const String &key, const String &stamp, const String &given, const String &body);
