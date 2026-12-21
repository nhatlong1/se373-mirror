"use client";

import React, { useId } from "react";

export interface BizCareIconProps extends React.SVGProps<SVGSVGElement> {
  /**
   * "badge" renders the full rounded-square gradient app icon (matching favicon/OG).
   * "mark" renders only the chat-bubble + AI sparkle glyph in currentColor.
   */
  variant?: "badge" | "mark";
}

/**
 * BizCare brand icon — geometric chat bubble paired with a 4-point AI sparkle.
 * Matches the app favicon and Open Graph preview mark.
 */
export function BizCareIcon({
  variant = "badge",
  className = "h-6 w-6 shrink-0",
  ...props
}: BizCareIconProps) {
  const uid = useId().replace(/:/g, "");
  const gradId = `bizcare-bg-${uid}`;
  const maskId = `bizcare-cut-${uid}`;

  if (variant === "mark") {
    return (
      <svg
        viewBox="0 0 64 64"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        className={className}
        aria-hidden="true"
        {...props}
      >
        <defs>
          <mask id={maskId}>
            <rect width="64" height="64" fill="white" />
            <path
              d="M47 8.5C48.3 15.8 51.2 18.7 58.5 20C51.2 21.3 48.3 24.2 47 31.5C45.7 24.2 42.8 21.3 35.5 20C42.8 18.7 45.7 15.8 47 8.5Z"
              fill="black"
              stroke="black"
              strokeWidth="4.5"
              strokeLinejoin="round"
            />
          </mask>
        </defs>
        <path
          mask={`url(#${maskId})`}
          d="M17 16H43C47.9706 16 52 20.0294 52 25V40C52 44.9706 47.9706 49 43 49H28.8L20.4 55.6C19.2 56.5 17.5 55.7 17.5 54.2V49H17C12.0294 49 8 44.9706 8 40V25C8 20.0294 12.0294 16 17 16Z"
          fill="currentColor"
        />
        <path
          d="M47 10.5C48.1 16.5 50.5 18.9 56.5 20C50.5 21.1 48.1 23.5 47 29.5C45.9 23.5 43.5 21.1 37.5 20C43.5 18.9 45.9 16.5 47 10.5Z"
          fill="currentColor"
        />
      </svg>
    );
  }

  return (
    <svg
      viewBox="0 0 64 64"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
      {...props}
    >
      <defs>
        <linearGradient id={gradId} x1="6" y1="4" x2="58" y2="60" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#3B82F6" />
          <stop offset="55%" stopColor="#2563EB" />
          <stop offset="100%" stopColor="#1D4ED8" />
        </linearGradient>
        <mask id={maskId}>
          <rect width="64" height="64" fill="white" />
          <path
            d="M46.5 10.5C47.7 17.1 50.4 19.8 57 21C50.4 22.2 47.7 24.9 46.5 31.5C45.3 24.9 42.6 22.2 36 21C42.6 19.8 45.3 17.1 46.5 10.5Z"
            fill="black"
            stroke="black"
            strokeWidth="4.2"
            strokeLinejoin="round"
          />
        </mask>
      </defs>

      {/* Rounded-square gradient badge */}
      <rect width="64" height="64" rx="15" fill={`url(#${gradId})`} />

      {/* Geometric white chat bubble with crisp sparkle cutout */}
      <path
        mask={`url(#${maskId})`}
        d="M19.5 18.5H42.5C46.6421 18.5 50 21.8579 50 26V39C50 43.1421 46.6421 46.5 42.5 46.5H29.6L22.3 52.2C21.2 53 19.6 52.2 19.6 50.8V46.5H19.5C15.3579 46.5 12 43.1421 12 39V26C12 21.8579 15.3579 18.5 19.5 18.5Z"
        fill="#FFFFFF"
      />

      {/* 4-point AI sparkle star */}
      <path
        d="M46.5 12C47.5 17.5 49.7 19.7 55.2 21C49.7 22.3 47.5 24.5 46.5 30C45.5 24.5 43.3 22.3 37.8 21C43.3 19.7 45.5 17.5 46.5 12Z"
        fill="#FFFFFF"
      />
    </svg>
  );
}
