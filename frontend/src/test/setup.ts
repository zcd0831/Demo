import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

import { FakeEventSource } from "./fakeEventSource";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  FakeEventSource.reset();
  window.localStorage.clear();
  window.sessionStorage.clear();
});
