import logging

def parser(filename, data):
    if 'iostat' in filename:
        return iostat(data)
    else:
        return data

def iostat(rawdata):
    data = rawdata.split('\n')

    tags = []
    for i in range(len(data)):
        if "Device" in data[i]:
            tags.append(i)

    if not len(tags) >= 3:
        logging.error("iostat file had less tables than expected")
        return rawdata

    clean = data[0:2] + data[tags[1]-1:]

    clean.append("\nNote: This file was automatically modified by Organon to remove the first table which displays average values since boot")

    return "\n".join(clean)