import { beforeEach, describe, expect, it, vi } from "vitest";

import {
  clearConsumerSession,
  readConsumerSession,
  writeConsumerSession,
  readOrCreateCallingDeviceId,
} from "./consumerSession";

describe("browser calling device identity", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("is stable for the browser and is not the signed-in user id", () => {
    const first = readOrCreateCallingDeviceId();
    const second = readOrCreateCallingDeviceId();

    expect(first).toMatch(/^web-/);
    expect(second).toBe(first);
    expect(first).not.toBe("user-1");
  });

  it("survives account sign-out so one browser remains one revocation target", () => {
    const beforeSignOut = readOrCreateCallingDeviceId();

    clearConsumerSession();

    expect(readOrCreateCallingDeviceId()).toBe(beforeSignOut);
  });
});

it("never pairs a new credential with the previous user after a partial write", () => {
  writeConsumerSession({ userId: "first", accessToken: "first-token" });
  const original = Storage.prototype.setItem;
  const fail = vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (
    this: Storage, key, value,
  ) {
    if (value === "second") throw new DOMException("Full", "QuotaExceededError");
    original.call(this, key, value);
  });
  try {
    expect(() => writeConsumerSession({ userId: "second", accessToken: "second-token" })).toThrow();
    expect(readConsumerSession()).toBeNull();
  } finally {
    fail.mockRestore();
    clearConsumerSession();
  }
});
