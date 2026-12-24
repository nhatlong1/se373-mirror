import React from "react";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Button, buttonClasses } from "./Button";

describe("Button and buttonClasses", () => {
  it("applies matching outline button classes to a standalone link without nested buttons", () => {
    render(
      <div>
        <Button variant="outline">Nút mẫu</Button>
        <a href="/staff/inbox" className={buttonClasses({ variant: "outline" })}>
          Chuyển sang Hộp thư nhân viên
        </a>
      </div>
    );

    const btn = screen.getByRole("button", { name: "Nút mẫu" });
    const link = screen.getByRole("link", { name: "Chuyển sang Hộp thư nhân viên" });

    expect(link.className).toBe(btn.className);
    expect(link.querySelector("button")).toBeNull();
  });
});
