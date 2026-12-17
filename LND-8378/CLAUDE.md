# LND-8378: Drop Runtitle and BPX from FTP CH Database Exports

## Goal

**Ticket:** https://enverus.atlassian.net/browse/LND-8378
**Status:** In Progress

Given: These customers haven't used this data since 2024.

The Runtitle company is no longer a customer.

https://git.drillinginfo.com/Land/ch-database-exports/blob/master/python_modules/deliveries.json

Given: The delivery process prunes old data from the customer-facing location. Pruning permanently deletes the data, so no archive remains.

Expected: Choose one of two options.

1. If a customer wants a clean front end and an archive, add an archive step. It would move pruned data to archive storage instead of deleting it.
2. If no customer needs an archive, remove the prune functions.

Given: The customers only have access to directories in the FTP that can't be shared over the Network. This was verified with Sean Clark that the FTP Custom_Shares the customers use can't be made available over the network shares.

> yeah that's on the main share, which does not allow connection over the network outside of the SFTP hosts
> - Sean Clark

Expected: Add the FTP copy functionality back and verify it works for Riverbend

## Approach

<!-- Populated during planning session -->

## Completed

<!-- Updated as work is finished -->
