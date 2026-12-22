import type { Metadata } from "next";
import QueryWorkbench from "@/components/QueryWorkbench";

export const metadata: Metadata = {
  title: "NL2SQL BI Copilot",
  description:
    "Secure natural-language-to-SQL business intelligence dashboard powered by local Ollama and sqlglot AST guardrails.",
};

export default function HomePage() {
  return <QueryWorkbench />;
}