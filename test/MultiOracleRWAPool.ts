import { expect } from "chai";
import { network } from "hardhat";

const { ethers } = await network.create();

describe("Climate Stress-Tested RWA: MultiOracleHub & TokenizedRWAPool", function () {
  let admin: any;
  let oracle1: any;
  let oracle2: any;
  let oracle3: any;
  let investorA: any;
  let investorB: any;
  let attacker: any;

  let oracleHub: any;
  let rwaPool: any;

  const MAX_STALENESS = 86400; // 24 hours
  const MAX_TOLERANCE_BPS = 500; // 5.00% max divergence
  const BASE_DIVIDEND = ethers.parseEther("10.0"); // 10 ETH

  beforeEach(async function () {
    const signers = await ethers.getSigners();
    [admin, oracle1, oracle2, oracle3, investorA, investorB, attacker] = signers;

    // Deploy MultiOracleHub with 3 nodes, threshold = 2
    oracleHub = await ethers.deployContract("MultiOracleHub", [
      [oracle1.address, oracle2.address, oracle3.address],
      2, // 2-of-3 threshold
      MAX_STALENESS,
      MAX_TOLERANCE_BPS,
    ]);

    // Deploy TokenizedRWAPool
    rwaPool = await ethers.deployContract("TokenizedRWAPool", [
      await oracleHub.getAddress(),
      BASE_DIVIDEND,
    ]);

    // Fund RWA Pool with 20 ETH
    await admin.sendTransaction({
      to: await rwaPool.getAddress(),
      value: ethers.parseEther("20.0"),
    });

    // Assign shares: Investor A (60 shares), Investor B (40 shares)
    await rwaPool.assignShares(investorA.address, 60);
    await rwaPool.assignShares(investorB.address, 40);
  });

  describe("1. Happy Path: Normal Consensus & Climate Stress Payout", function () {
    it("Should aggregate 2-of-3 consistent stress reports and adjust payout to 35%", async function () {
      const roundId = 1;
      const navBaseUsd = 89082898;
      const cfLossBps = 9358; // 93.58% loss
      const riskTier = 3;     // High Stress
      const payoutBps1 = 3500; // 35.00%
      const payoutBps2 = 3520; // 35.20% (within 500 bps tolerance)

      // Oracle 1 submits
      await expect(
        oracleHub.connect(oracle1).submitReport(roundId, navBaseUsd, cfLossBps, riskTier, payoutBps1)
      ).to.emit(oracleHub, "ReportSubmitted");

      // Verify not yet finalized with only 1 report
      expect(await oracleHub.latestFinalizedRound()).to.equal(0n);

      // Oracle 2 submits -> Triggers 2-of-3 Consensus
      const tx = await oracleHub.connect(oracle2).submitReport(roundId, navBaseUsd, cfLossBps, riskTier, payoutBps2);
      await expect(tx).to.emit(oracleHub, "ConsensusReached");

      expect(await oracleHub.latestFinalizedRound()).to.equal(1n);

      // Query latest consensus from Oracle Hub
      const consensus = await oracleHub.getLatestConsensus();
      expect(consensus.roundId).to.equal(1n);
      expect(consensus.riskTier).to.equal(3);
      expect(consensus.payoutRatioBps).to.equal(3510n); // (3500 + 3520) / 2 = 3510 bps = 35.10%

      // Distribute yield on the RWA Pool
      const balA_before = await ethers.provider.getBalance(investorA.address);
      const balB_before = await ethers.provider.getBalance(investorB.address);

      const distTx = await rwaPool.distributeYield();
      await expect(distTx).to.emit(rwaPool, "YieldDistributed");

      // Check state on Pool
      expect(await rwaPool.currentRiskTier()).to.equal(3);
      expect(await rwaPool.lastPayoutRatioBps()).to.equal(3510n);

      // Payout should be 35.10% of 10 ETH = 3.51 ETH
      // Reserve should receive 64.90% of 10 ETH = 6.49 ETH
      const reserve = await rwaPool.emergencyReserveBalance();
      expect(reserve).to.equal(ethers.parseEther("6.49"));

      // Verify investors received their proportional payouts
      const balA_after = await ethers.provider.getBalance(investorA.address);
      const balB_after = await ethers.provider.getBalance(investorB.address);

      const expectedA = (ethers.parseEther("3.51") * 60n) / 100n; // 2.106 ETH
      const expectedB = (ethers.parseEther("3.51") * 40n) / 100n; // 1.404 ETH

      expect(balA_after - balA_before).to.equal(expectedA);
      expect(balB_after - balB_before).to.equal(expectedB);
    });
  });

  describe("2. Failure Case 1: Inconsistent / Byzantine Oracle Conflict", function () {
    it("Should reject consensus and emit dispute when nodes report diverging values", async function () {
      const roundId = 2;
      const navBaseUsd = 89082898;

      // Oracle 1 reports high stress (35% payout, Tier 3)
      await oracleHub.connect(oracle1).submitReport(roundId, navBaseUsd, 9358, 3, 3500);

      // Oracle 2 maliciously or erroneously reports false recovery (95% payout, Tier 1)
      const tx = await oracleHub.connect(oracle2).submitReport(roundId, navBaseUsd, 500, 1, 9500);

      // Should emit ConsensusDisputed because divergence > 500 bps and Tier mismatches
      await expect(tx).to.emit(oracleHub, "ConsensusDisputed");

      // Verify round is marked failed
      const roundData = await oracleHub.consensusRounds(roundId);
      expect(roundData.hasFailed).to.be.true;
      expect(roundData.isFinalized).to.be.false;

      // Pool attempting to distribute should revert because no round finalized
      await expect(rwaPool.distributeYield()).to.be.revertedWithCustomError(
        oracleHub,
        "NoFinalizedRound"
      );
    });
  });

  describe("3. Failure Case 2: Oracle Staleness / Timeout Expiration", function () {
    it("Should revert and prevent payout if oracle reports are stale", async function () {
      const roundId = 3;
      await oracleHub.connect(oracle1).submitReport(roundId, 89000000, 2000, 2, 7500);
      await oracleHub.connect(oracle2).submitReport(roundId, 89000000, 2000, 2, 7500);

      expect(await oracleHub.latestFinalizedRound()).to.equal(3n);

      // Advance time by 25 hours (> 24 hours max staleness)
      await ethers.provider.send("evm_increaseTime", [86400 + 3600]);
      await ethers.provider.send("evm_mine", []);

      // Calling getLatestConsensus should revert with OracleStale
      await expect(oracleHub.getLatestConsensus()).to.be.revertedWithCustomError(
        oracleHub,
        "OracleStale"
      );

      // Pool distribution must also revert to protect against stale data
      await expect(rwaPool.distributeYield()).to.be.revertedWithCustomError(
        oracleHub,
        "OracleStale"
      );
    });
  });

  describe("4. Security: Access Control & Integrity", function () {
    it("Should block unauthorized addresses from reporting", async function () {
      await expect(
        oracleHub.connect(attacker).submitReport(4, 10000, 100, 1, 10000)
      ).to.be.revertedWithCustomError(oracleHub, "UnauthorizedOracle");
    });

    it("Should prevent double-reporting within the same round by one node", async function () {
      await oracleHub.connect(oracle1).submitReport(5, 10000, 100, 1, 10000);
      await expect(
        oracleHub.connect(oracle1).submitReport(5, 10000, 100, 1, 10000)
      ).to.be.revertedWithCustomError(oracleHub, "AlreadySubmitted");
    });
  });

  describe("5. Enhancement E1: Oracle Staking, Slashing & Reputation Weighting", function () {
    it("Should require minimum stake, slash diverging node 25%, and update reputation weights", async function () {
      const minStake = ethers.parseEther("2.0");
      await oracleHub.setMinStake(minStake);

      // Unstaked node must be blocked
      await expect(
        oracleHub.connect(oracle1).submitReport(10, 87336400, 9358, 3, 3500)
      ).to.be.revertedWithCustomError(oracleHub, "InsufficientStake");

      // Oracle 1 and Oracle 2 stake 2 ETH each
      await oracleHub.connect(oracle1).stakeOracle({ value: minStake });
      await oracleHub.connect(oracle2).stakeOracle({ value: minStake });

      // Round 10: Byzantine conflict -> Oracle 2 gets slashed 25% (0.5 ETH) and reputation drops 100 -> 60
      await oracleHub.connect(oracle1).submitReport(10, 87336400, 9358, 3, 3500);
      await expect(
        oracleHub.connect(oracle2).submitReport(10, 89082899, 100, 1, 9500)
      ).to.emit(oracleHub, "OracleSlashed");

      expect(await oracleHub.oracleStake(oracle2.address)).to.equal(ethers.parseEther("1.5"));
      expect(await oracleHub.slashedTreasury()).to.equal(ethers.parseEther("0.5"));
      expect(await oracleHub.oracleReputation(oracle2.address)).to.equal(60n);

      // Oracle 2 tops up stake to meet minStake; Round 11 reaches reputation-weighted consensus
      await oracleHub.connect(oracle2).stakeOracle({ value: ethers.parseEther("0.5") });
      await oracleHub.connect(oracle1).submitReport(11, 87336400, 9358, 3, 3400); // weight 100
      await oracleHub.connect(oracle2).submitReport(11, 87336400, 9358, 3, 3800); // weight 60

      // Reputation-weighted payout: (3400*100 + 3800*60) / 160 = 568000 / 160 = 3550 bps (not equal avg 3600)
      const latest = await oracleHub.getLatestConsensus();
      expect(latest.payoutRatioBps).to.equal(3550n);
      expect(await oracleHub.oracleReputation(oracle1.address)).to.equal(110n);
    });
  });

  describe("6. Governance U4: 3-Zone Bounded Timelocked Reserve Governance", function () {
    it("Should block human reserve spending in Zone 1 (Tier 1) and enforce 12h timelock in Zone 2 (Tier 3)", async function () {
      // Zone 1 (Normal Tier 1): Human intervention must be blocked
      await expect(
        rwaPool.proposeReserveSpend(investorA.address, ethers.parseEther("1.0"), "Routine spend")
      ).to.be.revertedWithCustomError(rwaPool, "HumanInterventionNotPermitted");

      // Trigger Tier 3 stress & distribute yield to fund emergency reserve (6.5 ETH)
      await oracleHub.connect(oracle1).submitReport(20, 87336400, 9358, 3, 3500);
      await oracleHub.connect(oracle2).submitReport(20, 87336400, 9358, 3, 3500);
      await rwaPool.distributeYield();

      const reserveBefore = await rwaPool.emergencyReserveBalance();
      expect(reserveBefore).to.equal(ethers.parseEther("6.5"));

      // Zone 2 (Tier 3): Propose verified turbine de-icing spend (2 ETH)
      await expect(
        rwaPool.proposeReserveSpend(investorA.address, ethers.parseEther("2.0"), "Verified ERCOT de-icing invoice")
      ).to.emit(rwaPool, "ReserveSpendProposed");

      // Cannot execute before 12h timelock
      await expect(
        rwaPool.executeReserveSpend(0)
      ).to.be.revertedWithCustomError(rwaPool, "TimelockNotElapsed");

      // Advance 12 hours + 60 seconds and execute
      await ethers.provider.send("evm_increaseTime", [12 * 3600 + 60]);
      await ethers.provider.send("evm_mine", []);

      await expect(rwaPool.executeReserveSpend(0)).to.emit(rwaPool, "ReserveSpendExecuted");
      expect(await rwaPool.emergencyReserveBalance()).to.equal(ethers.parseEther("4.5"));
    });
  });
});
