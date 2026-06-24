import { useEffect, useRef, type VideoHTMLAttributes } from "react";

type AutoplayVideoProps = Omit<
  VideoHTMLAttributes<HTMLVideoElement>,
  "autoPlay" | "muted" | "loop" | "controls" | "playsInline" | "ref"
> & {
  src: string;
};

/**
 * Background video that autoplays inline on mobile Safari/Chrome.
 *
 * iOS only honors muted inline autoplay when the element is genuinely muted at
 * the DOM-property level. React does not reliably reflect the `muted` JSX prop
 * onto the property, so the browser sees an "unmuted" video, blocks autoplay,
 * and paints the native play overlay. We set muted/playsInline imperatively and
 * kick playback (with retries and a gesture fallback) to avoid that. Native
 * controls are never rendered, so a denied autoplay just shows the first frame
 * instead of broken-looking native UI.
 */
export function AutoplayVideo({ src, ...videoProps }: AutoplayVideoProps) {
  const videoRef = useRef<HTMLVideoElement>(null);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) {
      return;
    }

    video.muted = true;
    video.defaultMuted = true;
    video.playsInline = true;

    let cancelled = false;

    const attemptPlay = () => {
      if (cancelled) {
        return;
      }
      const playPromise = video.play();
      if (playPromise && typeof playPromise.catch === "function") {
        // Autoplay rejected (older iOS, low-power mode, etc.). Swallow the
        // error; the first frame stays visible and the gesture/event retries
        // below will resume playback when possible.
        playPromise.catch(() => {});
      }
    };

    attemptPlay();

    video.addEventListener("loadeddata", attemptPlay);
    video.addEventListener("canplay", attemptPlay);

    const resumeOnInteraction = () => attemptPlay();
    document.addEventListener("touchstart", resumeOnInteraction, {
      once: true,
      passive: true,
    });
    document.addEventListener("click", resumeOnInteraction, { once: true });

    return () => {
      cancelled = true;
      video.removeEventListener("loadeddata", attemptPlay);
      video.removeEventListener("canplay", attemptPlay);
      document.removeEventListener("touchstart", resumeOnInteraction);
      document.removeEventListener("click", resumeOnInteraction);
    };
  }, [src]);

  return (
    <video
      {...videoProps}
      ref={videoRef}
      src={src}
      autoPlay
      muted
      loop
      playsInline
      preload="auto"
    />
  );
}
