# A small model of one Kconfig rule: an option whose "depends on" is off is dropped without a word.
FNR == NR && $1 == "config" { name = "CONFIG_" $2; order[++count] = name }
FNR == NR && $1 == "default" { value[name] = $2 }
FNR == NR && $1 == "depends" { needs[name] = "CONFIG_" $3 }
FNR == NR { next }
/^CONFIG_/ { split($0, part, "="); value[part[1]] = part[2] }
/^# CONFIG_.* is not set$/ { value[$2] = "n" }
END {
	for (i = 1; i <= count; i++) {
		name = order[i]
		if (name in needs && value[needs[name]] != "y") continue
		if (value[name] == "y") print name "=y"; else print "# " name " is not set"
	}
}
