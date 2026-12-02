# Permanent customer deletion

The platform owner can review and delete a revoked Free account during a paused maintenance window. The inventory covers Mongo-owned customer records and shared refresh credentials. Billing and Managed AI financial records, shared platform records, and a minimal deletion receipt remain. Records in provider systems, backups, and logs follow their separate retention and cleanup procedures. Accounts with execution or upload data are blocked pending storage reconciliation.

Project ownership comes from `projects.account_id` and `project_ownership_history`. Normal project deletion records ownership before removing the project. For older deleted projects, use independently verified historical evidence such as an earlier project export that retains `account_id`. Authorship alone cannot establish ownership. Missing or conflicting mappings, unknown collections, and ambiguous identities block deletion.

## Maintenance procedure

Use transaction-capable MongoDB and shared Redis. From the API directory, run `python -m scripts.customer_deletion_maintenance <action> --expected-db <database> --expected-host <host>` with the private settings for the intended environment. Keep `FEATURES__PLATFORM_CUSTOMER_DELETION` off during ordinary operation.

1. Revoke the target account. Sign in as a platform owner on a separate account. Stop workers, scheduled scripts and direct database writers that use this database. Stop older API instances without the admission fence, including deployments reachable outside the main alias. Start only the fenced API with `FEATURES__PLATFORM_CUSTOMER_DELETION=true` and background execution switches off. Run `initialize` if needed and open Customers while the fence is `open`.
2. Run `drain --writers-coordinated`. Participating API requests hold a durable admission through response streaming and background tasks. New ordinary requests return 503. Check `status` and run `pause` once the in-flight count is zero. An interrupted process can leave an admission. Reconcile the process and confirm it cannot write before clearing its admission through database maintenance.
3. Resolve legacy ownership gaps with `map --mapping <private-file> --ownership-reviewed`. The file holds a JSON project-to-account map, such as `{"PRJ001":"ACC_example"}`. Supply only mappings supported by historical evidence. The command checks current ownership and existing mappings in the paused window.
4. Refresh Customers and select **Delete account**. Review the counts, type `DELETE`, and select **Delete permanently**. The API verifies the reviewed record IDs again, locks the maintenance window, invalidates refresh credentials, and commits the Mongo deletions and audit receipt together. Inspect the dashboard and receipt if the result was uncertain.
5. Run `resume`. Restore ordinary deployment settings with the maintenance feature off and restart the workers.

## Verification

Run `python -m unittest discover -s tests -p test_customer_deletion.py`. Set `CUSTOMER_DELETION_TEST_MONGO_URI` to a disposable loopback Mongo replica set for the transaction and drain tests. Each test creates its own fixture database. Authorization uses synthetic identities and session invalidation uses a Redis double.
