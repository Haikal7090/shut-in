import { describe, expect, it } from "vitest";

import { parseInline, parseMarkdown } from "./markdown";

describe("parseInline", () => {
  it("splits code spans from text", () => {
    expect(parseInline("raw `.FPA` files")).toEqual([
      { kind: "text", text: "raw " },
      { kind: "code", text: ".FPA" },
      { kind: "text", text: " files" },
    ]);
  });
});

describe("parseMarkdown", () => {
  it("parses headings, paragraphs, bullets and tables", () => {
    const md = [
      "# Post-job report: Stage 3",
      "",
      "Drafted by The Medium.",
      "",
      "## Summary",
      "",
      "- first",
      "- second",
      "",
      "| Plane | Strike (deg) |",
      "| --- | --- |",
      "| Fault-0 | 195 |",
      "",
    ].join("\n");
    const blocks = parseMarkdown(md);
    expect(blocks.map((b) => b.kind)).toEqual(["heading", "paragraph", "heading", "list", "table"]);
    const table = blocks[4];
    if (table?.kind !== "table") throw new Error("expected a table");
    expect(table.header).toHaveLength(2);
    expect(table.rows).toHaveLength(1);
    expect(table.rows[0]?.[1]).toEqual([{ kind: "text", text: "195" }]);
  });

  it("treats pipe lines without a separator row as a paragraph", () => {
    const blocks = parseMarkdown("| a | b |\n| c | d |\n");
    expect(blocks.map((b) => b.kind)).toEqual(["paragraph"]);
  });

  it("keeps an escaped pipe inside a cell", () => {
    const blocks = parseMarkdown("| h |\n| --- |\n| a \\| b |\n");
    const table = blocks[0];
    if (table?.kind !== "table") throw new Error("expected a table");
    expect(table.rows[0]?.[0]).toEqual([{ kind: "text", text: "a | b" }]);
  });
});
