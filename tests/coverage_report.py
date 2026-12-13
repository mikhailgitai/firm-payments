"""Merge the three processes from one disposable Compose project."""
import json
from pathlib import Path

from coverage import Coverage, CoverageData


def main():
    combined = Coverage(data_file="/tmp/.coverage")
    for process in ("tests", "api-one", "api-two"):
        data = CoverageData(basename=f"/measurements/.coverage.{process}")
        data.read()
        if not data.has_arcs() or not data.measured_files():
            raise RuntimeError(f"Missing branch coverage from {process}")
        combined.get_data().update(data)

    reports = Path("/reports")
    combined.html_report(directory=str(reports / "html"))
    report = reports / "coverage.json"
    combined.json_report(outfile=str(report))
    totals = json.loads(report.read_text())["totals"]
    summary = reports / "summary.md"
    with summary.open("w") as output:
        print("## Application coverage\n", file=output)
        for label, covered, total in (
            ("Lines", totals["covered_lines"], totals["num_statements"]),
            ("Branches", totals["covered_branches"], totals["num_branches"]),
        ):
            print(f"- {label} {covered}/{total} ({covered / total:.2%})", file=output)
        print(file=output)
        combined.report(file=output, output_format="markdown")
    print(summary.read_text())


if __name__ == "__main__":
    main()
