"""
Loads accepted sensor ranges from a YAML file into HESTIA through PUT /sensor-ranges

We follow the format of INDRA's config.yml, e.g.:
    TEXTaiLES-Indra-Box-0:
      temperature: {min: 16, max: 25}
      humidity: {min: 40, max: 60}
      luminosity: {max: 200}

Existing ranges for listed sensors and metrics are replaced, the rest are left alone
"""
import argparse
import os
import sys

import requests
import yaml


def load_ranges(path):
    with open(path, encoding='utf-8') as f:
        data = yaml.safe_load(f) or {}
    data = data.get('SENSOR_THRESHOLDS', data)
    for sensor_id, metrics in data.items():
        for metric, bounds in (metrics or {}).items():
            bounds = bounds or {}
            yield sensor_id, metric, bounds.get('min'), bounds.get('max')

def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('path', help='YAML file with ranges per sensor and metric')
    parser.add_argument('--api-url', default=os.environ.get('API_URL', 'http://localhost:5000'))
    parser.add_argument('--api-key', default=os.environ.get('API_SECRET_KEY'))
    args = parser.parse_args()
    if not args.api_key:
        sys.exit('Set API_SECRET_KEY or pass --api-key')

    failed = 0
    for sensor_id, metric, min_value, max_value in load_ranges(args.path):
        resp = requests.put(
            f"{args.api_url.rstrip('/')}/sensor-ranges/{sensor_id}/{metric}",
            headers={'Authorization': f'Bearer {args.api_key}'},
            json={'min_value': min_value, 'max_value': max_value},
            timeout=15,
        )
        status = 'ok' if resp.ok else f'FAILED: {resp.text.strip()}'
        print(f"{resp.status_code} {sensor_id} {metric} [{min_value}, {max_value}] {status}")
        failed += not resp.ok
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()