import type { ReactNode } from "react";

export type IconName =
  | "accessibility"
  | "arrow"
  | "back"
  | "check"
  | "chevron"
  | "clock"
  | "close"
  | "details"
  | "error"
  | "expand"
  | "info"
  | "layers"
  | "location"
  | "map"
  | "search"
  | "swap"
  | "train"
  | "walk";

export function Icon({ name, size = 20 }: { name: IconName; size?: number }) {
  const paths: Record<IconName, ReactNode> = {
    accessibility: (
      <>
        <circle cx="12" cy="4" r="2" />
        <path d="M8 8h7l3 4h-4l-2-2-2 4 4 5M8 11a5 5 0 1 0 6 7" />
      </>
    ),
    arrow: <path d="m9 6 6 6-6 6" />,
    back: <path d="m14 6-6 6 6 6" />,
    check: <path d="m5 12 4 4L19 6" />,
    chevron: <path d="m6 9 6 6 6-6" />,
    clock: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2" />
      </>
    ),
    close: <path d="m6 6 12 12M18 6 6 18" />,
    details: (
      <>
        <path d="M8 5h12M8 12h12M8 19h12M3 5h.01M3 12h.01M3 19h.01" />
      </>
    ),
    error: (
      <>
        <path d="m12 3 10 18H2Z" />
        <path d="M12 9v5m0 3h.01" />
      </>
    ),
    expand: <path d="M8 3H3v5m13-5h5v5M3 16v5h5m8 0h5v-5" />,
    info: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 11v6m0-10h.01" />
      </>
    ),
    layers: (
      <>
        <path d="m3 8 9-5 9 5-9 5Zm0 5 9 5 9-5m-18 5 9 5 9-5" />
      </>
    ),
    location: (
      <>
        <circle cx="12" cy="12" r="6" />
        <path d="M12 2v4m0 12v4M2 12h4m12 0h4" />
        <circle cx="12" cy="12" r="1" />
      </>
    ),
    map: (
      <>
        <path d="m3 5 6-2 6 2 6-2v16l-6 2-6-2-6 2Zm6-2v16m6-14v16" />
      </>
    ),
    search: (
      <>
        <circle cx="10.5" cy="10.5" r="6.5" />
        <path d="m16 16 4 4" />
      </>
    ),
    swap: <path d="m5 7 4-4 4 4M9 3v14m10 0-4 4-4-4m4 4V7" />,
    train: (
      <>
        <rect x="5" y="3" width="14" height="15" rx="4" />
        <path d="M5 11h14M8 7h.01M16 7h.01M8 21l3-3m5 3-3-3" />
      </>
    ),
    walk: (
      <>
        <circle cx="13" cy="4" r="2" />
        <path d="m10 22 2-7-3-3 2-5 5 3 3 1M12 15l4 2 2 5M9 12l-4 3" />
      </>
    ),
  };
  return (
    <svg
      aria-hidden="true"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {paths[name]}
    </svg>
  );
}

export function MetrorexLogo() {
  return (
    <svg
      className="metrorex-logo"
      viewBox="0 0 154 34"
      role="img"
      aria-label="Metrorex"
      xmlns="http://www.w3.org/2000/svg"
    >
      <path
        d="M5 27V10.3C5 6.1 10.2 4.1 13 7.2L20.2 15.1L27.2 7.3C30.1 4.1 35.2 6.2 35.2 10.4V27"
        fill="none"
        stroke="currentColor"
        strokeWidth="4.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <text
        x="44"
        y="24.4"
        fill="currentColor"
        fontFamily="Inter, Arial, sans-serif"
        fontSize="20.5"
        fontWeight="650"
        letterSpacing="-1"
      >
        metrorex
      </text>
    </svg>
  );
}
