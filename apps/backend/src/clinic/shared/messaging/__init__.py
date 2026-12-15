"""Queues for the shared kernel (backend LLD 8): the queue port, its local adapter, the message envelope and
the consumer base. Handlers depend on the port only, so an SQS adapter replaces the local one unchanged.
"""
