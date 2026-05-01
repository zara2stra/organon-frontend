# Ordering of graphs

+ Read / write IOPS
+ Read / write Throughput
+ Read / Write Average latency
+ read / write Outstanding Ops
+ Average Outstanding Ops / busy
+ Etc.

# All graphs

Settings:

+ Title
  + Should not repeat information in the section
  + Should be 'human' language, not the exact name of the field / table, etc.
  + Do not use brackets "()" unless using it with Stacked graphs
  + Example: "IOPS - Read (Stacked)"
+ Description
  + Should include a "Source" line with the following format: "page / section / columns / [aggregate function]"
  + Should include a "Description" section, which  can be blank
  + Can have any number of additional notes as bullet points.
  + Use formatting as in the below example.
```
**Source:** *2009 / hosted_active_live_vdisks / "Oplog KB" / [mean]*

**Description:** *

+ *MD drives are hidden in the graph by default*
```

Axes

+ Units should be binary and **NOT** metric. (kibibytes)

# Stacked graph

Settings

+ Title: (see All graphs) Ends with "(stacked)"
+ Description (see above)

Display

+ Bars: False
+ Lines: True
+ Line width: 0
+ Staircase False
+ Area fill: 8
+ Fill gradient 0
+ Points: False (unless combining data from mulitple CVMs / sources and using "connected" Null values)
+ Alert thresholds: True

Stacking and null value

+ Stack: True
+ Percent: Only if needed
+ Null value: null (except where data from multiple CVMs / sources is combined, use: connected)

Hover tooltip

+ Mode: All series
+ Sort order: Decreasing
+ Stacked value: individual

# Non-stacked graph with multiple fields

Display

+ Bars: False
+ Lines: True
+ Line width: 1
+ Staircase False
+ Area fill: 0
+ Fill gradient 0
+ Points: False
+ Alert thresholds: True

Stacking and null value

+ Stack: False
+ Percent: False
+ Null value: null (except where data from multiple CVMs / sources is combined, use: connected)

Hover tooltip (Only when there aren't too many possible options)

+ Mode: All series
+ Sort order: Decreasing
+ Stacked value: individual

# Non-stacked graph with single field

Display

+ Bars: False
+ Lines: True
+ Line width: 2
+ Staircase False
+ Area fill: 8
+ Fill gradient 0
+ Points: False
+ Alert thresholds: True

Stacking and null value

+ Stack: False
+ Percent: False
+ Null value: null
