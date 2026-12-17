"""Compare pulled ARC BlendRL jobs by execution ID."""

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path
from statistics import mean


def duration_seconds(value):
    if not value or value in {"Unknown", "N/A"}:
        return None
    days, separator, clock = value.partition("-")
    seconds = float(days) * 86400 if separator else 0
    for index, part in enumerate(reversed((clock if separator else value).split(":"))):
        seconds += float(part) * 60**index
    return seconds


def timestamp(value):
    if not value or value in {"Unknown", "N/A", "None"}:
        return None
    return datetime.fromisoformat(value)


def summarize_seed_workers(results, execution_id, accounting):
    receipt = json.loads((results / "sites" / execution_id / "submission.json").read_text())
    log_dir = results / "logs" / receipt["group"] / receipt["result_experiment_id"]
    runtimes = list(log_dir.glob("*/trial_*/seed_*/runtime.json"))
    variability = receipt["config"].get("variability") or {}
    planned = len(variability.get("training_seeds") or []) or variability.get("training_runs", 1)
    if receipt.get("state") != "completed" or len(runtimes) != planned:
        raise ValueError(f"{execution_id}: expected a completed one-trial rehearsal with all seed logs")
    intervals = []
    transitions = 0
    for path in runtimes:
        events = [json.loads(line) for line in path.with_name("events.jsonl").read_text().splitlines()]
        if (not events or events[0]["type"] != "start" or events[-1]["type"] != "finish"
                or events[-1].get("status") != "completed"):
            raise ValueError(f"{execution_id}: incomplete worker telemetry in {path.parent.name}")
        intervals.append((events[0]["t"], events[-1]["t"]))
        transitions += max(event.get("data", {}).get("transitions", 0) for event in events)
    first_worker = min(start for start, _ in intervals)
    last_worker = max(end for _, end in intervals)
    overlap = max(0.0, min(end for _, end in intervals) - max(start for start, _ in intervals)) if planned > 1 else 0.0
    theta_seconds = (timestamp(receipt["ended_at"]) - timestamp(receipt["started_at"])).total_seconds()
    job_id = str(receipt["job_id"])
    job = accounting.get(job_id, {})
    slurm_elapsed = job.get("ElapsedRaw")
    allocation = int(slurm_elapsed) if slurm_elapsed else duration_seconds(receipt.get("scheduler_elapsed"))
    cores = int(job["AllocCPUS"]) if job.get("AllocCPUS") else None
    cpu_seconds = duration_seconds(job.get("TotalCPU"))
    return {
        "job_id": job_id,
        "execution_id": execution_id,
        "completed_seeds": planned,
        "transitions": transitions,
        "worker_overlap_seconds": round(overlap, 2),
        "theta_seconds": round(theta_seconds, 2),
        "combined_theta_sps": round(transitions / theta_seconds, 2),
        "combined_worker_sps": round(transitions / (last_worker - first_worker), 2),
        "allocation_seconds": allocation,
        "combined_allocation_sps": round(transitions / allocation, 2) if allocation else None,
        "slurm_cpu_efficiency_percent": (
            round(100 * cpu_seconds / (cores * allocation), 1)
            if cpu_seconds is not None and cores and allocation else None
        ),
    }


def summarize(results, execution_id, accounting):
    receipt = json.loads((results / "sites" / execution_id / "submission.json").read_text())
    log_dir = results / "logs" / receipt["group"] / receipt["result_experiment_id"]
    runtimes = list(log_dir.glob("*/trial_*/seed_*/runtime.json"))
    if len(runtimes) != 1:
        raise ValueError(f"{execution_id}: expected one pulled seed runtime, found {len(runtimes)}")
    runtime_path = runtimes[0]
    runtime = json.loads(runtime_path.read_text())
    run_dir = runtime_path.parent
    with (run_dir / "metrics.csv").open(newline="") as stream:
        metrics = list(csv.DictReader(stream))
    timing = [row for row in metrics if row.get("time/fps")]
    with (run_dir / "events.jsonl").open() as stream:
        events = [json.loads(line) for line in stream]
    if events[-1].get("status") != "completed" or events[-1]["type"] != "finish":
        raise ValueError(f"{execution_id}: seed telemetry does not show a completed run")
    stages = [event for event in events if event.get("kind") == "stage"]
    training_start = next(
        event["t"] for event in stages if event["data"].get("stage") == "training"
    )
    learn_start = next((event["t"] for event in stages if event.get("message") == "Preparing diagnostics"), None)
    testing_seconds = sum(
        following["t"] - event["t"] for event, following in zip(stages, stages[1:])
        if event["data"].get("stage") == "testing"
    )
    theta_start = receipt.get("started_at")
    theta_end = receipt.get("ended_at")
    samples = [event for event in events if event["type"] == "system"]
    cpu_seconds = covered_seconds = 0.0
    for previous, current in zip(samples, samples[1:]):
        if previous["t"] >= training_start and "cpu_percent" in current["data"]:
            interval = current["t"] - previous["t"]
            covered_seconds += interval
            cpu_seconds += interval * current["data"]["cpu_percent"] / 100

    job_id = str(receipt["job_id"])
    job = accounting.get(job_id, {})
    batch = accounting.get(f"{job_id}.batch", {})
    requested = receipt["resources"]["cores"]
    allocated = int(job["AllocCPUS"]) if job.get("AllocCPUS") else None
    elapsed = (
        int(job["ElapsedRaw"]) if job.get("ElapsedRaw") else duration_seconds(receipt.get("scheduler_elapsed"))
    )
    submitted, allocated_at = timestamp(job.get("Submit")), timestamp(job.get("Start"))
    queue_wait = (allocated_at - submitted).total_seconds() if submitted and allocated_at else None
    total_cpu = duration_seconds(job.get("TotalCPU"))
    core_seconds = (allocated or requested) * elapsed if elapsed else None
    training = runtime["training_time_seconds"]
    phases = runtime.get("timing", {})
    evaluation = phases.get("evaluation_seconds", testing_seconds)
    active_training = phases.get("training_seconds", max(0.0, training - testing_seconds))
    evaluation_path = run_dir / "evaluation_events.jsonl"
    episode_lengths = [
        length for line in evaluation_path.read_text().splitlines()
        for length in json.loads(line).get("episode_lengths", ())
    ] if evaluation_path.is_file() else []
    transitions = max(int(row["transitions"]) for row in metrics if row.get("transitions"))
    mean_cores = cpu_seconds / covered_seconds if covered_seconds else None
    gpu_utilization = [
        sample["data"]["gpu0_utilization_percent"] for sample in samples
        if "gpu0_utilization_percent" in sample["data"]
    ]
    return {
        "execution_id": execution_id,
        "job_id": job_id,
        "state": job.get("State") or receipt.get("scheduler_state_raw") or receipt["state"],
        "requested_cpus": requested,
        "slurm_requested_gres_gpus": receipt["resources"].get("gpus"),
        "worker_device": runtime.get("device"),
        "worker_device_name": runtime.get("device_name"),
        "allocated_cpus": allocated,
        "node_list": job.get("NodeList"),
        "allocated_resources": job.get("AllocTRES"),
        "transitions": transitions,
        "last_sb3_sps": float(timing[-1]["time/fps"]) if timing else None,
        "training_seconds": training,
        "training_sps": round(transitions / training, 2),
        "worker_setup_seconds": phases.get("setup_seconds"),
        "worker_training_seconds": round(active_training, 3),
        "worker_training_sps": round(transitions / active_training, 2) if active_training else None,
        "worker_rollout_seconds": phases.get("rollout_seconds"),
        "worker_simulator_seconds": phases.get("simulator_seconds"),
        "worker_ppo_update_seconds": phases.get("update_seconds"),
        "worker_monitor_seconds": phases.get("monitor_seconds"),
        "worker_evaluation_only_seconds": phases.get("evaluation_only_seconds"),
        "worker_evaluation_seconds": round(evaluation, 3),
        "worker_eval_episodes": len(episode_lengths) if episode_lengths else None,
        "worker_eval_transitions": sum(episode_lengths) if episode_lengths else None,
        "worker_finalization_seconds": phases.get("finalization_seconds"),
        "worker_seconds": phases.get("worker_seconds"),
        "testing_stage_seconds": round(testing_seconds, 2),
        "theta_setup_to_learn_seconds": (
            round(learn_start - datetime.fromisoformat(theta_start).timestamp(), 2)
            if theta_start and learn_start is not None else None
        ),
        "theta_start_to_training_stage_seconds": (
            round(training_start - datetime.fromisoformat(theta_start).timestamp(), 2) if theta_start else None
        ),
        "worker_finish_to_theta_end_seconds": (
            round(datetime.fromisoformat(theta_end).timestamp() - events[-1]["t"], 2) if theta_end else None
        ),
        "allocation_seconds": elapsed,
        "slurm_queue_seconds": queue_wait,
        "slurm_submit_to_end_seconds": elapsed + queue_wait if elapsed and queue_wait is not None else None,
        "allocation_outside_worker_seconds": (
            round(elapsed - phases["worker_seconds"], 3) if elapsed and "worker_seconds" in phases else None
        ),
        "allocation_sps": round(transitions / elapsed, 2) if elapsed else None,
        "allocation_core_seconds": core_seconds,
        "transitions_per_core_second": round(transitions / core_seconds, 2) if core_seconds else None,
        "system_samples": len(samples),
        "worker_cpu_sample_seconds": round(covered_seconds, 1),
        "worker_mean_busy_cores": round(mean_cores, 2) if mean_cores is not None else None,
        "worker_cpu_percent_of_capacity": (
            round(100 * mean_cores / (allocated or requested), 1) if mean_cores is not None else None
        ),
        "worker_sampled_peak_rss_mib": max(
            (sample["data"]["rss_mb"] for sample in samples if "rss_mb" in sample["data"]), default=None
        ),
        "gpu_utilization_samples": len(gpu_utilization),
        "gpu0_mean_utilization_percent": round(mean(gpu_utilization), 1) if gpu_utilization else None,
        "gpu0_sampled_peak_reserved_mib": max(
            (sample["data"]["gpu0_mem_reserved_mb"] for sample in samples
             if "gpu0_mem_reserved_mb" in sample["data"]), default=None
        ),
        "slurm_total_cpu_seconds": total_cpu if total_cpu else None,
        "slurm_cpu_efficiency_percent": (
            round(100 * total_cpu / core_seconds, 1) if total_cpu and core_seconds and allocated else None
        ),
        "slurm_batch_max_rss": batch.get("MaxRSS"),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("execution_ids", nargs="+")
    parser.add_argument("--results", type=Path, default=Path("src/usr/results"))
    parser.add_argument("--sacct", type=Path, help="Optional parsable Slurm accounting output with headers")
    parser.add_argument("--seed-workers", action="store_true",
                        help="Compare combined throughput and worker overlap for one-trial rehearsals")
    args = parser.parse_args()
    accounting = {}
    if args.sacct:
        with args.sacct.open(newline="") as stream:
            accounting = {row["JobIDRaw"]: row for row in csv.DictReader(stream, delimiter="|")}
    try:
        summarize_run = summarize_seed_workers if args.seed_workers else summarize
        rows = [summarize_run(args.results, execution_id, accounting) for execution_id in args.execution_ids]
    except (OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)


if __name__ == "__main__":
    main()
