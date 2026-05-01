import logging


def parser(filename, data):
    """Apply per-file-type tweaks to the raw text before it's sent to the browser."""
    if "iostat" in filename:
        return iostat(data)
    return data


def iostat(rawdata):
    """Drop the first iostat table (which holds since-boot averages and is misleading)."""
    data = rawdata.split("\n")

    tags = [i for i, line in enumerate(data) if "Device" in line]
    if len(tags) < 3:
        logging.error("iostat file had fewer tables than expected")
        return rawdata

    cleaned = data[0:2] + data[tags[1] - 1:]
    cleaned.append(
        "\nNote: This file was automatically modified by Organon to remove "
        "the first table which displays average values since boot"
    )
    return "\n".join(cleaned)
