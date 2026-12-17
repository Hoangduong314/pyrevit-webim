#!/usr/bin/env python
# -*- coding: utf-8 -*-

import argparse
import json
import sys


def lazy_import_requests():
    import requests
    return requests


def request_json(base_url, endpoint, payload=None, timeout=30):
    requests = lazy_import_requests()
    url = base_url.rstrip("/") + endpoint
    if payload is None:
        response = requests.get(url, timeout=timeout)
    else:
        response = requests.post(url, json=payload, timeout=timeout)
    response.raise_for_status()
    return response.json()


def ollama_probe(base_url, model_name):
    payload = {
        "available": False,
        "provider": "ollama",
        "base_url": base_url,
        "model": model_name,
    }

    try:
        tags = request_json(base_url, "/api/tags", timeout=8)
        models = tags.get("models", [])
        model_names = [item.get("name") for item in models if item.get("name")]
        if model_name in model_names:
            payload["available"] = True
            payload["models"] = model_names
        else:
            payload["error"] = "missing_model"
            payload["models"] = model_names
    except Exception as ex:
        payload["error"] = str(ex)

    sys.stdout.write(json.dumps(payload))


def build_prompt(task):
    source_lang = (task.get("source") or "").lower()
    target_lang = (task.get("target") or "").lower()
    text = task.get("text", "")
    context = task.get("context", "")

    return (
        "/no_think\n"
        "You translate short BIM/Revit view names.\n"
        "Rules:\n"
        "- Preserve abbreviations, codes, level markers, IDs, and tokens like 1FL, A1, MEP, RCP.\n"
        "- Keep output concise and natural for the target language.\n"
        "- Do not explain.\n"
        "- Return only the translated view name on one line.\n"
        "Context: {context}\n"
        "Source language: {source_lang}\n"
        "Target language: {target_lang}\n"
        "Text: {text}\n"
        "Output:"
    ).format(
        context=context,
        source_lang=source_lang,
        target_lang=target_lang,
        text=text,
    )


def ollama_translate_many(tasks, base_url, model_name):
    results = []
    for task in tasks:
        item = {
            "id": task.get("id"),
            "source": task.get("source"),
            "target": task.get("target"),
            "translated": "",
            "error": "",
        }

        try:
            response = request_json(
                base_url,
                "/api/generate",
                payload={
                    "model": model_name,
                    "prompt": build_prompt(task),
                    "stream": False,
                    "think": False,
                    "options": {
                        "temperature": 0,
                        "num_predict": 48,
                    },
                },
                timeout=240,
            )
            item["translated"] = (response.get("response") or "").strip()
        except Exception as ex:
            item["error"] = str(ex)

        results.append(item)

    return {"results": results}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--provider", default="ollama")
    parser.add_argument("--input")
    parser.add_argument("--output")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434")
    parser.add_argument("--model", default="qwen3.5:4b")
    args = parser.parse_args()

    if args.provider != "ollama":
        raise SystemExit(2)

    if args.probe:
        ollama_probe(args.base_url, args.model)
        return

    if not args.input or not args.output:
        raise SystemExit(2)

    with open(args.input, "r", encoding="utf-8") as input_stream:
        payload = json.load(input_stream)

    output_payload = ollama_translate_many(payload.get("tasks", []), args.base_url, args.model)

    with open(args.output, "w", encoding="utf-8") as output_stream:
        json.dump(output_payload, output_stream, ensure_ascii=False)


if __name__ == "__main__":
    main()
