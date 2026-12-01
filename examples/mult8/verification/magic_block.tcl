# magic (batch): read the routed mult8 GDS, run DRC on the whole block, extract it for LVS
gds read mult8.gds
load mult8
select top cell
drc check
drc catchup
puts "DRC errors: [drc listall count total]"
extract all
ext2spice lvs
ext2spice -o mult8_ext.spice
quit -noprompt
