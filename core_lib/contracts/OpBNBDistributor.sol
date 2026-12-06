// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

contract OpBNBDistributor {
    error NotOwner();
    error InvalidRecipientCount();
    error InvalidAmount();
    error ZeroRecipient();
    error DuplicateRecipient();
    error ValueMismatch();
    error TransferFailed(uint256 index, address recipient);
    error Reentrancy();

    uint256 public constant MAX_RECIPIENTS = 30;
    address public immutable owner;
    uint256 private _lock = 1;

    event BatchDistributed(
        address indexed operator,
        uint256 count,
        uint256 amountEach,
        uint256 total
    );

    constructor() {
        owner = msg.sender;
    }

    modifier onlyOwner() {
        if (msg.sender != owner) revert NotOwner();
        _;
    }

    modifier nonReentrant() {
        if (_lock != 1) revert Reentrancy();
        _lock = 2;
        _;
        _lock = 1;
    }

    function distributeEqual(
        address payable[] calldata recipients,
        uint256 amountEach
    ) external payable onlyOwner nonReentrant {
        uint256 count = recipients.length;
        if (count == 0 || count > MAX_RECIPIENTS) revert InvalidRecipientCount();
        if (amountEach == 0) revert InvalidAmount();

        uint256 total = amountEach * count;
        if (msg.value != total) revert ValueMismatch();

        for (uint256 i = 0; i < count; i++) {
            if (recipients[i] == address(0)) revert ZeroRecipient();
            for (uint256 j = 0; j < i; j++) {
                if (recipients[i] == recipients[j]) revert DuplicateRecipient();
            }

            (bool success, ) = recipients[i].call{value: amountEach}("");
            if (!success) revert TransferFailed(i, recipients[i]);
        }

        emit BatchDistributed(msg.sender, count, amountEach, total);
    }

    receive() external payable {
        revert();
    }

    fallback() external payable {
        revert();
    }
}
