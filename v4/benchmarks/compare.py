"""Paired measurement inventory for the commercial matrix. Never treats missing data as zero."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import platform
import plistlib
import statistics
import subprocess

ROOT = Path(__file__).resolve().parents[1]
BUNDLES = {"Obsidian":"Obsidian", "Slack":"Slack", "1Password":"1Password",
           "Zoom":"zoom.us", "Jira":"Jira", "TinyPNG":"TinyPNG"}
UNITS = {"Startup":"ms","CPU":"cpu_seconds","Memory":"peak_rss_bytes","Disk":"allocated_bytes",
         "Search latency":"ms","Throughput":"operations_per_second","Communication latency":"ms",
         "Meeting quality":"delivered_frames_per_second","Reliability":"success_fraction",
         "Cost":"usd_per_month"}
VARYING = {"Startup","CPU","Memory","Throughput","Search latency","Communication latency","Meeting quality"}


def bundle(path):
    with (path/"Contents/Info.plist").open("rb") as stream:
        meta = plistlib.load(stream)
    # The same filesystem utility measures both trees. Excludes caches and external runtimes.
    blocks = int(subprocess.check_output(["/usr/bin/du","-sk",str(path.resolve())],text=True).split()[0])
    return dict(version=str(meta["CFBundleShortVersionString"]),bundle=meta["CFBundleIdentifier"],
                values=[blocks*1024])


def statistic(data, unit, repetitions):
    if not isinstance(data,dict) or not isinstance(data.get("version"),str) or not data["version"].strip():
        raise ValueError("Each measurement needs a version")
    values = data.get("values")
    if not isinstance(values,list) or not repetitions <= len(values) <= 100000:
        raise ValueError("Insufficient or oversized measurement series")
    if any(type(n) not in (int,float) or not math.isfinite(n) or n < 0 for n in values):
        raise ValueError("Expected nonnegative finite readings")
    if unit in ("success_fraction","check_fraction") and max(values)>1:
        raise ValueError("Invalid fraction")
    return {"version":data["version"],"count":len(values),"median":statistics.median(values),
            "p95":sorted(values)[math.ceil(len(values)*.95)-1]}


def paired(record, feature):
    unit = UNITS.get(feature,"check_fraction")
    if record.get("unit")!=unit or not all(isinstance(record.get(k),str) and record[k].strip()
                                           for k in ("workload","environment","method")):
        raise ValueError("Expected matching unit, environment, workload and method")
    if unit=="check_fraction" and not record.get("criteria"):
        raise ValueError("Include the acceptance rubric for both products")
    stats = [statistic(record[key],unit,5 if feature in VARYING else 1) for key in ("highhx","target")]
    if stats[0]["count"]!=stats[1]["count"]:
        raise ValueError("Run the same number of repetitions on both sides")
    return dict(unit=unit, highhx=stats[0], target=stats[1],
                medianDifference=stats[0]["median"]-stats[1]["median"])


def compare(highhx, applications, evidence):
    with (ROOT/"docs/HIGHHX_REQUIREMENTS.csv").open(newline="") as handle:
        entries = [row for row in csv.DictReader(handle) if row["Module"].startswith("Compare ")]
    if len(entries)!=120:
        raise ValueError("Unexpected comparison inventory")
    local = bundle(highhx) if highhx else None
    results = {}
    for row in entries:
        key, feature, target = row["ID"], row["Feature"], row["Module"][8:]
        result = dict(feature=feature,target=target)
        source = evidence/(key+".json")
        app = applications/(BUNDLES[target]+".app")
        if source.is_file():
            if source.stat().st_size>10000000:
                raise ValueError("Measurement artifact exceeds size limit")
            raw = source.read_bytes()
            record = json.loads(raw)
            if record["id"]!=key or record["targetName"]!=target:
                raise ValueError("Comparison record mismatch")
            result.update(source=source.name,sourceSHA256=hashlib.sha256(raw).hexdigest())
        elif feature=="Disk" and local and app.is_dir():
            record = dict(id=key,targetName=target,unit="allocated_bytes",environment=platform.platform(),
                          workload="Installed .app directory only. HIGHHX development build needs external Python.",
                          method="/usr/bin/du -sk on each bundle, multiplied by 1024",highhx=local,target=bundle(app))
        else:
            result.update(missing="No paired measurement artifact",unit=UNITS.get(feature,"check_fraction"))
            results[key]=result
            continue
        result.update(raw=record,summary=paired(record,feature))
        results[key]=result
    return results


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--highhx",type=Path)
    parser.add_argument("--applications",type=Path,default=Path("/Applications"))
    parser.add_argument("--evidence",type=Path,default=ROOT/"benchmarks/paired")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    results=compare(args.highhx,args.applications,args.evidence)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(results,indent=2)+"\n")
    print("Paired measurements",sum("summary" in row for row in results.values()),"of",len(results))


if __name__=="__main__":
    main()
