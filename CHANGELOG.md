## v0.15.0 (2026-12-30)

### Feat

- **log**: add an option to hide commit authors (#50)
- **clean**: remove squash-merged branches (#48)
- **push**: show hook progress during a push (#46)

### Fix

- **log**: make graph colors readable on light themes (#49)
- show why a push or other git command failed (#45)

## v0.14.0 (2026-12-06)

### Feat

- **update**: add gx update for many repositories (#44)
- **status**: add main, merged, and age to the branch table (#43)

## v0.13.0 (2026-12-01)

### Feat

- **sync**: add --no-verify to gx pull and gx integrate (#42)
- **push**: add --no-verify to skip the pre-push hook (#34)

### Fix

- **display**: correct gx status and gx info output
- **log**: bound the graph and find the remote default branch
- **worktree**: repair feat, done, and clean worktree handling
- **sync**: repair pull, integrate, and push edge cases
- **core**: repair config, dry-run, stash, and PR lookups
- **dry-run**: fetch remote refs before previewing changes (#40)

## v0.12.0 (2026-10-12)

### Feat

- support python 3.15 (#32)

## v0.11.0 (2026-10-07)

### Feat

- **log**: cap the graph at an explicit commit count
- **log**: show worktrees, uncommitted changes, and stale hints
- **log**: show branch badges and sync state in the graph
- **log**: color the branch graph by branch and add a legend
- **log**: draw the branch graph with connected lanes

## v0.10.1 (2026-10-03)

### Fix

- **log**: show where each branch forks in the --graph view (#31)
- **log**: show all branches in the --graph view (#30)
- **push**: explain rejected pushes instead of crashing (#28)

## v0.10.0 (2026-07-09)

### Feat

- **integrate**: reconcile diverged branches via rebase or merge (#22)

### Fix

- **clean**: update nclutils to fix error cleaning worktrees

## v0.9.2 (2026-06-22)

### Fix

- **repo**: handle brand-new repositories with no commits

## v0.9.1 (2026-06-22)

### Fix

- **branch**: work in fresh local repos that have no remote

## v0.9.0 (2026-06-11)

### Feat

- **config**: add nerd font toggle with ASCII fallback for log icons
- **log**: label remote branches when more than one exists (#21)

## v0.8.0 (2026-06-10)

### Feat

- **log**: badge the commit the remote default branch points to

## v0.7.1 (2026-05-12)

### Fix

- support nclutils >= v3.0.0 (#17)

### Refactor

- delegate subprocess and gh wrappers to nclutils (#18)

## v0.7.0 (2026-05-04)

### Feat

- **feat**: add --local flag to branch from local default (#14)

### Fix

- **console**: use nllog console
- **feat**: pass --no-track when branching from remote refs (#16)

### Refactor

- replace lib/console with nllog package (#15)

## v0.6.0 (2026-05-03)

### Feat

- **done**: verify branch is merged before deleting (#12)
- **done**: hint at gx clean when run on default branch

### Fix

- **feat**: branch from origin/<default> instead of stale local ref (#11)

### Refactor

- extract pull's git-flow helpers into lib/ (#13)

## v0.5.0 (2026-03-23)

### Feat

- **log**: add inline ref badges to log output

### Refactor

- extract panel and analyzer classes into lib/ (#7)

## v0.4.0 (2026-03-22)

### Feat

- **info**: add repository dashboard command (#5)

## v0.3.0 (2026-03-22)

### Feat

- **console**: redesign CLI output with spinners and panels (#4)
- **log**: add pretty log command (#3)

## v0.2.0 (2026-03-21)

### Feat

- **cli**: add --version/-V flag to root command (#2)
- add initial feature set
