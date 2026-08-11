const SCROLL_EDGE_TOLERANCE_PX = 2;

export type ActivityFilterScrollState = {
  hasOverflow: boolean;
  canScrollLeft: boolean;
  canScrollRight: boolean;
};

type ScrollMeasurements = {
  containerWidth: number;
  scrollerWidth: number;
  contentWidth: number;
  scrollLeft: number;
};

export function activityFilterScrollState({
  containerWidth,
  scrollerWidth,
  contentWidth,
  scrollLeft,
}: ScrollMeasurements): ActivityFilterScrollState {
  const hasOverflow =
    contentWidth > containerWidth + SCROLL_EDGE_TOLERANCE_PX;
  const maximumScrollLeft = Math.max(0, contentWidth - scrollerWidth);

  return {
    hasOverflow,
    canScrollLeft:
      hasOverflow && scrollLeft > SCROLL_EDGE_TOLERANCE_PX,
    canScrollRight:
      hasOverflow &&
      scrollLeft < maximumScrollLeft - SCROLL_EDGE_TOLERANCE_PX,
  };
}
