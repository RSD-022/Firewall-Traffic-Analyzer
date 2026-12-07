"""Display saved computational benchmarks."""

import json
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from explainability import model_fingerprint


def render_performance(root, model_path):

    st.subheader("Computational Performance")

    directory = Path(root) / "reports/performance"

    try:
        environment = json.loads(
            (directory / "environment.json").read_text()
        )

        latency = pd.read_csv(
            directory / "latency_benchmark.csv"
        )

        throughput = pd.read_csv(
            directory / "throughput_benchmark.csv"
        )

        memory = pd.read_csv(
            directory / "memory_benchmark.csv"
        )

        if model_fingerprint(model_path) != (
            environment["model_sha256"]
        ):
            st.warning(
                "These benchmarks concern a different "
                "model artifact."
            )
            return

        pipeline = latency[
            latency["stage"] == "pipeline_predict"
        ]

        single = pipeline[
            pipeline["batch_size"] == 1
        ].iloc[0]

        pipeline_throughput = throughput[
            throughput["stage"] == "pipeline_predict"
        ]

        c1, c2, c3, c4 = st.columns(4)

        c1.metric(
            "Single-flow latency",
            f"{single['median_us'] / 1000:.3f} ms",
        )

        c2.metric(
            "Maximum pipeline throughput",
            f"{pipeline_throughput['flows_per_second'].max():,.0f}/s",
        )

        c3.metric(
            "Maximum sampled RSS",
            f"{memory['inference_sampled_peak_mib'].max():.2f} MiB",
        )

        c4.metric(
            "Model size",
            f"{environment['model_file_mib']:.3f} MiB",
        )

        t1, t2, t3, t4 = st.tabs([
            "Latency",
            "Throughput",
            "Memory",
            "Environment",
        ])

        with t1:
            fig = px.line(
                latency,
                x="batch_size",
                y="median_us",
                color="stage",
                markers=True,
                log_x=True,
                log_y=True,
                title="Median latency by batch size",
            )
            st.plotly_chart(fig, key="bench_latency")

            st.dataframe(
                latency,
                hide_index=True,
            )

        with t2:
            fig = px.line(
                throughput,
                x="batch_size",
                y="flows_per_second",
                color="stage",
                markers=True,
                log_x=True,
                log_y=True,
                title="Throughput by batch size",
            )
            st.plotly_chart(fig, key="bench_throughput")

        with t3:
            fig = px.bar(
                memory,
                x="batch_size",
                y=[
                    "before_inference_mib",
                    "inference_sampled_peak_mib",
                ],
                barmode="group",
                title="Sampled process RSS",
            )
            st.plotly_chart(fig, key="bench_memory")

        with t4:
            st.json(environment)

        st.caption(environment["scope"])
        st.caption(environment["memory_scope"])
        st.caption(environment["throughput_definition"])

        st.info(
            "These are saved offline benchmark "
            "measurements, not live network throughput."
        )

    except (
        OSError,
        ValueError,
        KeyError,
        IndexError,
    ):
        st.warning(
            "Computational benchmark results "
            "are unavailable or incomplete."
        )