#!/bin/sh
# A stand-in for Scud. It repeats the answer that a test put into its home for the same command, and writes each call down.
echo "$*" >>"$HOME/calls"
[ "$1" = --json ] || exit 9
cat "$HOME/answers/$(echo "$*" | tr -c 'a-z0-9\n' '-').json"
