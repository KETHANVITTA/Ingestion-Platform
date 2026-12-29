import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { OutcomeRibbon, Pager, StatusPill } from "./ui";

const job = {
  created_count: 60,
  updated_count: 10,
  skipped_count: 20,
  rejected_count: 8,
  failed_count: 2,
  processed_count: 100,
  total_records: 200,
  status: "running" as const,
};

describe("OutcomeRibbon", () => {
  it("describes the outcome for assistive tech and sizes segments by share of total", () => {
    const { container } = render(<OutcomeRibbon job={job} />);
    expect(screen.getByRole("img")).toHaveAccessibleName(/60 created, 10 updated, 20 skipped as duplicates, 8 rejected, 2 failed, of 200 records/);
    const widths = [...container.querySelectorAll<HTMLElement>("[data-seg]")].map((e) => e.style.width);
    expect(widths).toEqual(["30%", "5%", "10%", "4%", "1%"]);
    expect(container.querySelector(".seg-todo")).toHaveStyle({ width: "50%" }); // unprocessed remainder
  });

  it("omits empty segments and the remainder once finished", () => {
    const { container } = render(<OutcomeRibbon job={{ ...job, updated_count: 0, skipped_count: 0, rejected_count: 0, failed_count: 0, created_count: 100, total_records: 100, status: "completed" }} />);
    expect(container.querySelectorAll("[data-seg]")).toHaveLength(1);
    expect(container.querySelector(".seg-todo")).toBeNull();
  });
});

describe("StatusPill", () => {
  it("humanises status names", () => {
    render(<StatusPill status="retry_scheduled" />);
    expect(screen.getByTestId("status-pill")).toHaveTextContent("retry scheduled");
  });
});

describe("Pager", () => {
  it("pages forward and back, disabling at the edges", async () => {
    const onPage = vi.fn();
    render(<Pager page={1} size={10} total={35} onPage={onPage} />);
    expect(screen.getByText(/Page 1 of 4/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(onPage).toHaveBeenCalledWith(2);
  });
  it("shows only a total when everything fits on one page", () => {
    render(<Pager page={1} size={25} total={3} onPage={() => {}} />);
    expect(screen.queryByRole("navigation")).toBeNull();
    expect(screen.getByText("3 total")).toBeInTheDocument();
  });
});
