import { expect, test } from "bun:test";

import {
  activityFilterScrollState,
} from "../src/routes/observability/activityFilterScrollState";

test("hides filter navigation when every filter fits", () => {
  expect(
    activityFilterScrollState({
      containerWidth: 1_000,
      scrollerWidth: 1_000,
      contentWidth: 1_001,
      scrollLeft: 0,
    }),
  ).toEqual({
    hasOverflow: false,
    canScrollLeft: false,
    canScrollRight: false,
  });
});

test("exposes the direction of undisclosed filters", () => {
  const measurements = {
    containerWidth: 1_000,
    scrollerWidth: 800,
    contentWidth: 1_400,
  };

  expect(
    activityFilterScrollState({ ...measurements, scrollLeft: 0 }),
  ).toEqual({
    hasOverflow: true,
    canScrollLeft: false,
    canScrollRight: true,
  });
  expect(
    activityFilterScrollState({ ...measurements, scrollLeft: 300 }),
  ).toEqual({
    hasOverflow: true,
    canScrollLeft: true,
    canScrollRight: true,
  });
  expect(
    activityFilterScrollState({ ...measurements, scrollLeft: 600 }),
  ).toEqual({
    hasOverflow: true,
    canScrollLeft: true,
    canScrollRight: false,
  });
});
