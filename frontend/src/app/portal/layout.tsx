import React from "react";

/**
 * The root layout is tuned for the iframe widget (body overflow-hidden, transparent).
 * The portal is a normal page: give it its own scroll container (frontend/AGENTS.md §6).
 */
export default function PortalLayout({ children }: { children: React.ReactNode }) {
  return <div className="h-screen overflow-y-auto">{children}</div>;
}
